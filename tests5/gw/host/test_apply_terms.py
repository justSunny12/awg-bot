"""Транзакция env + link (`apply`) — сроки ожидания юнита, замок применения при сравнении, откат строк юнита при
занятой обвязке, отказ записи в базу посреди транзакции.

Цена ошибки: юнит, ставящий пакеты дольше короткого срока, получает «ещё применяю», а повтор документа видит строки
стоящими и отвечает «без изменений» без итога и без отката — сервер считает раздел применённым при отказавшем юните;
откат, не дождавшийся перезапуска юнита, отвечает раньше, чем обвязка вернулась; повтор документа посреди чужой
транзакции отвечает «применено», а она потом откатывается; строки юнита, не возвращённые из-за чужого прогона, при
прежнем конфиге линка — «зелёная сверка при неработающем доступе»; запись в базу, отказавшая посреди изменений на
хосте (место на карте кончилось), — исключение вместо отката.
"""
from __future__ import annotations

import sqlite3
from typing import Any

import pytest

from awgbot.agent.gw.host.model import REASSERT_WAIT_S, UNIT_WAIT_S
from awgbot.agent.gw.host.store import LINK_TXN, OWED, SEEN
from awgbot.agent.kernel.state import State

from ._make import (ADMIN, LINK_KA, LINK_MOVED, LINK_TEXT, Scene, behind, env_put, host_stand, link_conf, overtaken, ran,
                    refusal)

NEW_ADMIN = "198.51.100.70"
POLL_S = 5                                   # опрос юнита и повтор строк юнита — по докстроке сборки
UNIT_BACK_S = 120                            # откат строк юнита при занятой обвязке — по договору `apply` (120 с)


def _db_full(monkeypatch: pytest.MonkeyPatch, scene: Scene, tried: list[tuple[str, int]]) -> None:
    """Любая запись ключей состояния отказывает, как при кончившемся месте на карте; в `tried` — пары (ключ, сколько
    записей на хосте было к этой попытке)."""
    def put(self: State, key: str, value: str, *, skip_same: bool = False) -> bool:
        tried.append((key, len(scene.writes())))
        raise sqlite3.OperationalError("database or disk is full")

    def delete(self: State, key: str) -> None:
        tried.append((key, len(scene.writes())))
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(State, "put", put)
    monkeypatch.setattr(State, "delete", delete)


def _only_the_debt_after_the_last_restart(scene: Scene, tried: list[tuple[str, int]]) -> None:
    """Посреди изменений на хосте в базу не пишем: пробовали только снять долг и журнал линка и только после
    последнего перезапуска юнита."""
    writes = scene.writes()
    last = len(writes) - writes[::-1].index("link.gw_reassert")
    assert tried and OWED in {k for k, _ in tried} <= {OWED, LINK_TXN}, tried
    assert all(n >= last for _, n in tried), (tried, writes)


def _activating_for(scene: Scene, seconds: int) -> None:
    """После перезапуска юнит обвязки ещё запускается `seconds` секунд подставных часов (опрос — раз в 5 с)."""
    scene.unit_seq.extend(["activating"] * (seconds // POLL_S + 1))


def _restarting(after: str = "fresh") -> Scene:
    scene = Scene(link_how="restarted", link_after=after)
    scene.link_age(600)
    return scene


# ── отказ записи в базу ──────────────────────────────────────────────────────
def test_a_full_database_after_a_tick_tries_the_facts_only_after_the_last_host_write(tmp_path, monkeypatch):
    """Такт был — транзакция правит отпечаток в фактах: и эту запись пробуют только после последней записи на хосте."""
    st, scene = host_stand(tmp_path, _restarting("fresh"))
    st.api.observed(st.api.probe())
    tried = _db_full_from_the_first_host_write(scene, monkeypatch)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert (got.state, got.how) == ("ok", "restarted")
    last = len(scene.writes())
    assert {k for k, _ in tried} == {OWED, SEEN, LINK_TXN}, tried
    assert all(n >= last for k, n in tried if k == SEEN), (tried, scene.writes())


def _db_full_from_the_first_host_write(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, int]]:
    """База кончается сразу после записи долга перевыставления (он пишется до первой записи на хосте)."""
    tried: list[tuple[str, int]] = []
    scene.on("link.gw_env_put", lambda **_: _db_full(monkeypatch, scene, tried))
    return tried


def test_a_full_database_does_not_break_an_apply_that_restarts_the_link(tmp_path, monkeypatch):
    st, scene = host_stand(tmp_path, _restarting("fresh"))
    tried = _db_full_from_the_first_host_write(scene, monkeypatch)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert (got.state, got.how) == ("ok", "restarted")
    _only_the_debt_after_the_last_restart(scene, tried)


def test_a_full_database_does_not_stop_the_rollback_of_a_link_without_a_handshake(tmp_path, monkeypatch):
    st, scene = host_stand(tmp_path, _restarting("none"))
    tried = _db_full_from_the_first_host_write(scene, monkeypatch)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert (got.state, got.why) == ("failed", "no_handshake")
    assert scene.link_text == LINK_TEXT and scene.env.admin_ips == (ADMIN,), "откат не дошёл до конца"
    _only_the_debt_after_the_last_restart(scene, tried)


# ── сроки ожидания юнита ─────────────────────────────────────────────────────
def test_a_unit_running_past_the_short_term_is_waited_for_up_to_the_reassert_term(tmp_path):
    """Перезапуск юнита служба хоста отрезала по сроку вызова, юнит ставит пакеты ещё 11 минут — итог дождались."""
    scene = Scene()
    scene.reasserts.append(refusal("link.gw_reassert", "timeout", "unit"))
    scene.on("link.gw_reassert", lambda **_: _activating_for(scene, 660))
    st, _ = host_stand(tmp_path, scene)
    start = scene.epoch()
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.why) == ("ok", ""), got
    assert scene.epoch() - start >= 660
    assert scene.ops().count("link.gw_reassert") == 1, "юнит перезапущен повторно поверх идущего"


def test_a_unit_still_running_after_both_terms_is_retry_and_is_not_rolled_back(tmp_path):
    scene = Scene()
    scene.reasserts.append(refusal("link.gw_reassert", "timeout", "unit"))
    st, _ = host_stand(tmp_path, scene)
    scene.on("link.gw_reassert", lambda **_: setattr(scene, "unit", "activating"))
    start = scene.epoch()
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why) == ("retry", "still_applying")
    waited = scene.epoch() - start
    assert REASSERT_WAIT_S + UNIT_WAIT_S - POLL_S <= waited <= REASSERT_WAIT_S + UNIT_WAIT_S + 2 * POLL_S, waited
    assert scene.env.admin_ips == (NEW_ADMIN,) and scene.link_text == LINK_KA, "откат поверх идущего прогона"


def test_a_unit_that_failed_after_the_long_wait_is_rolled_back(tmp_path):
    scene = Scene()
    scene.reasserts.append(refusal("link.gw_reassert", "timeout", "unit"))
    scene.on("link.gw_reassert", lambda **_: (_activating_for(scene, 400), setattr(scene, "unit", "failed")))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why) == ("failed", "reassert")
    assert scene.env.admin_ips == (ADMIN,) and scene.link_text == LINK_TEXT


def test_a_cut_run_that_fails_into_the_pause_before_its_restart_is_rolled_back_without_waiting(tmp_path):
    """Прогон, снятый службой хоста по сроку, упал, и юнит ждёт своего перезапуска (`activating` без задания с итогом
    отказа): прогона нет — откат сразу, а не ожидание до срока и «ещё применяю»."""
    scene = Scene()
    scene.reasserts.append(refusal("link.gw_reassert", "timeout", "unit"))

    def cut(**_: Any) -> None:
        scene.unit, scene.unit_result = "activating", "exit-code"
        scene.on("link.gw_reassert", lambda **_: setattr(scene, "unit_result", "success") or setattr(scene, "unit",
                                                                                                         "active"))
    scene.on("link.gw_reassert", cut)
    st, _ = host_stand(tmp_path, scene)
    start = scene.epoch()
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why) == ("failed", "reassert"), got
    assert scene.env.admin_ips == (ADMIN,) and scene.link_text == LINK_TEXT, "без отката"
    assert scene.epoch() - start < POLL_S, "упавший прогон в паузе ждали как идущий"
    assert scene.ops().count("link.gw_reassert") == 2, "откат не перезапустил юнит"


def test_the_rollback_waits_for_a_unit_restart_cut_by_its_term(tmp_path):
    """Откат перезапускает юнит; служба хоста отрезала перезапуск по сроку — откат ждёт юнит, а не отвечает сразу."""
    scene = Scene()
    scene.reasserts.extend([ran("refused", why="nft_rejected"), refusal("link.gw_reassert", "timeout", "unit")])

    def first(**_: Any) -> None:
        scene.on("link.gw_reassert", lambda **_: _activating_for(scene, 400))
    scene.on("link.gw_reassert", first)
    st, _ = host_stand(tmp_path, scene)
    start = scene.epoch()
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.why) == ("failed", "reassert")
    assert scene.epoch() - start >= 400, "откат ответил, не дождавшись перезапуска юнита"
    assert not scene.unit_seq, "юнит в откате не опрашивали до конца его запуска"


def test_the_rollback_stops_waiting_for_the_unit_at_the_reassert_term(tmp_path):
    scene = Scene()
    scene.reasserts.extend([ran("refused", why="nft_rejected"), refusal("link.gw_reassert", "timeout", "unit")])

    def first(**_: Any) -> None:
        scene.on("link.gw_reassert", lambda **_: setattr(scene, "unit", "activating"))
    scene.on("link.gw_reassert", first)
    st, _ = host_stand(tmp_path, scene)
    start = scene.epoch()
    assert st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None).state == "failed"
    waited = scene.epoch() - start
    assert REASSERT_WAIT_S - POLL_S <= waited <= REASSERT_WAIT_S + 2 * POLL_S, waited


# ── сравнение под замком применения ─────────────────────────────────────────
def test_a_repeat_of_the_same_document_during_an_apply_waits_and_sees_its_rollback(tmp_path):
    """Повтор того же документа посреди транзакции (строки юнита уже новые) ждёт её конца: она откатилась — повтор
    применяет заново, а не отвечает «применено» по строкам, которые вот-вот вернут."""
    scene = Scene()
    scene.reasserts.append(ran("refused", why="nft_rejected"))
    st, _ = host_stand(tmp_path, scene)
    doc = env_put(ADMIN_IPS=NEW_ADMIN)
    box = behind(scene, "link.gw_reassert", lambda: st.api.apply(doc, None))
    first = st.api.apply(doc, None)
    assert first.state == "failed"
    box["thread"].join(10)
    assert not box["thread"].is_alive() and "error" not in box, box.get("error")
    assert box["alive"] is True and box["early"] == [], f"повтор не ждал замка применения: {box['early']}"
    assert overtaken(box) == [], f"повтор вошёл в службу хоста посреди транзакции: {overtaken(box)}"
    again = box["out"]
    assert (again.state, again.changed) == ("ok", ("ADMIN_IPS",)), again
    assert scene.env.admin_ips == (NEW_ADMIN,)


def test_an_unchanged_document_still_answers_unchanged_without_writes(tmp_path):
    st, scene = host_stand(tmp_path)
    got = st.api.apply(env_put(), link_conf(LINK_TEXT))
    assert (got.state, got.changed, got.how) == ("ok", (), "unchanged")
    assert scene.writes() == []


# ── откат строк юнита при занятой обвязке ────────────────────────────────────
def test_a_busy_plumbing_on_the_rollback_unit_step_is_retried_before_the_old_link(tmp_path):
    scene = _restarting("none")
    st, _ = host_stand(tmp_path, scene)
    busy = refusal("link.gw_env_put", "busy", "script", "")
    scene.on("link.gw_link_apply", lambda **_: scene.fail("link.gw_env_put", busy, times=2))
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert (got.state, got.why, got.back) == ("failed", "no_handshake", "")
    assert scene.env.admin_ips == (ADMIN,), "строки юнита не возвращены после «занято»"
    w = scene.writes()
    assert w[-3:] == ["link.gw_env_put", "link.gw_link_apply", "link.gw_reassert"], w
    assert w.count("link.gw_env_put") == 4, f"строки юнита не повторены: {w}"


def test_a_rollback_unit_step_busy_past_its_term_says_so_and_still_returns_the_link(tmp_path):
    scene = _restarting("none")
    st, _ = host_stand(tmp_path, scene)
    busy = refusal("link.gw_env_put", "busy", "script", "")
    marks: dict[str, int] = {}

    def held(**_: Any) -> None:
        marks["at"] = scene.epoch()
        scene.fail("link.gw_env_put", busy, times=1000)
    scene.on("link.gw_link_apply", held)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert (got.state, got.back) == ("failed", "unit_restore"), "откат промолчал о невозвращённых строках юнита"
    assert scene.link_text == LINK_TEXT, "прежний конфиг линка не поставлен после срока повтора строк юнита"
    assert scene.writes()[-1] == "link.gw_reassert"
    assert scene.epoch() - marks["at"] >= UNIT_BACK_S, "строки юнита бросили раньше срока повтора"


def test_a_substantive_refusal_on_the_rollback_unit_step_is_not_retried(tmp_path):
    scene = _restarting("none")
    st, _ = host_stand(tmp_path, scene)
    scene.on("link.gw_link_apply", lambda **_: scene.fail("link.gw_env_put", times=5))
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert got.back == "unit_restore"
    assert scene.writes().count("link.gw_env_put") == 2, "отказ по существу повторяли как «занято»"
    assert scene.link_text == LINK_TEXT
