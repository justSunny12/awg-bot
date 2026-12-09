"""Транзакция env + link: долг перевыставления — запись в базе до первой записи на хосте; повтор того же документа при
стоящем долге не «без изменений»; такт довыставляет по долгу; выход «ничего не тронуто» снимает только свой долг.

Цена ошибки: строки юнита или конфиг линка встали, а прогон обвязки по ним не подтверждён (ответ потерян, юнит ещё
ставил пакеты, агент перезапустился посреди ожидания apt) — повтор документа видит всё стоящим и отвечает «применено»,
а обвязка работает по прежним строкам: VPN-транзит не поднят, список SSH-доступа прежний, сервер считает документ
применённым. Долг в памяти не пережил бы перезапуск агента; долг, поставленный после первой записи, не пережил бы
падения между ними.
"""
from __future__ import annotations

import dataclasses
import sqlite3
from typing import Any

import pytest

from awgbot.agent.gw.host.model import REASSERT_GAP_S, Stale
from awgbot.agent.gw.host.store import OWED
from awgbot.agent.kernel.state import State
from tests5.kit import refused

from ._make import ADMIN, LINK_KA, LINK_TEXT, Killed, Scene, env_put, host_stand, link_conf, refusal, restart

NEW_ADMIN = "198.51.100.70"
OTHER_ADMIN = "198.51.100.71"


def _written_then_lost(scene: Scene, error: BaseException) -> None:
    """Строки юнита встали, а ответ службы хоста до агента не дошёл (`error`)."""
    def hook(**_: Any) -> None:
        scene.env = dataclasses.replace(scene.env, admin_ips=(NEW_ADMIN,))
        scene.fail("link.gw_env_put", error)
    scene.on("link.gw_env_put", hook)


def _still_applying(scene: Scene) -> None:
    """Перезапуск юнита служба хоста отрезала по сроку вызова, юнит запускается дальше всех сроков ожидания."""
    scene.reasserts.append(refusal("link.gw_reassert", "timeout", "unit"))
    scene.on("link.gw_reassert", lambda **_: setattr(scene, "unit", "activating"))


def _restarts(scene: Scene) -> int:
    return scene.ops().count("link.gw_reassert")


def _owed_after_still_applying(tmp_path: Any) -> tuple[Any, Scene]:
    scene = Scene()
    _still_applying(scene)
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.why) == ("retry", "still_applying"), got
    return st, scene


# ── повтор документа ─────────────────────────────────────────────────────────
def test_a_repeat_after_a_lost_answer_reasserts_once_and_then_is_unchanged(tmp_path):
    scene = Scene()
    _written_then_lost(scene, refusal("link.gw_env_put", "timeout", ""))
    st, _ = host_stand(tmp_path, scene)
    assert (st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None).why) == "unknown"
    assert _restarts(scene) == 0
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.changed, got.how) == ("ok", (), "unchanged"), got
    assert _restarts(scene) == 1, "повтор при долге ответил «без изменений», не перевыставив обвязку"
    st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert _restarts(scene) == 1, "долг не снят перевыставлением"


def test_the_debt_outlives_an_agent_restart_between_the_unit_write_and_its_answer(tmp_path):
    scene = Scene()
    _written_then_lost(scene, Killed())
    st, _ = host_stand(tmp_path, scene)
    with pytest.raises(Killed):
        st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    scene.revive()
    st = restart(st, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.how) == ("ok", "unchanged"), got
    assert _restarts(scene) == 1, "долг не пережил перезапуск агента (или ставился после записи на хосте)"


def test_a_repeat_while_the_unit_still_starts_waits_and_does_not_restart_it(tmp_path):
    st, scene = _owed_after_still_applying(tmp_path)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.why) == ("retry", "still_applying"), got
    assert _restarts(scene) == 1, "юнит перезапущен поверх идущего прогона"
    scene.unit = "active"
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.how) == ("ok", "unchanged"), got
    assert _restarts(scene) == 2, "срок ожидания юнита снял долг"


def test_a_repeat_whose_reassert_fails_is_failed_with_the_unit_lines_named(tmp_path):
    st, scene = _owed_after_still_applying(tmp_path)
    scene.unit = "failed"
    scene.reasserts.append(refusal("link.gw_reassert"))
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.why, got.back, got.changed) == ("failed", "reassert", "unit_restore", ()), got
    assert scene.env.admin_ips == (NEW_ADMIN,), "строки юнита тронуты без отката"


# ── постановка долга ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("admin", [NEW_ADMIN, ADMIN], ids=["unit", "link_only"])
def test_a_debt_that_did_not_reach_the_database_touches_nothing(tmp_path, monkeypatch, admin):
    st, scene = host_stand(tmp_path)
    real = State.put

    def put(self: State, key: str, value: str, *, skip_same: bool = False) -> bool:
        if key == OWED:
            raise sqlite3.OperationalError("database or disk is full")
        return real(self, key, value, skip_same=skip_same)

    monkeypatch.setattr(State, "put", put)
    got = st.api.apply(env_put(ADMIN_IPS=admin), link_conf(LINK_KA))
    assert (got.state, got.why) == ("failed", "store_write"), got
    assert scene.writes() == [], "хост тронут без записанного долга"
    assert scene.env.admin_ips == (ADMIN,) and scene.link_text == LINK_TEXT


# ── такт ─────────────────────────────────────────────────────────────────────
def test_the_tick_reasserts_by_the_debt_once(tmp_path):
    st, scene = _owed_after_still_applying(tmp_path)
    scene.unit = "active"
    scene.clock.shift(seconds=REASSERT_GAP_S)
    assert st.api.heal(Stale()).reasserted == ("repair",)
    assert _restarts(scene) == 2
    scene.clock.shift(seconds=REASSERT_GAP_S)
    assert st.api.heal(Stale()).reasserted == ()
    assert st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None).how == "unchanged" and _restarts(scene) == 2


def test_the_tick_does_not_reassert_by_the_debt_while_the_unit_starts(tmp_path):
    st, scene = _owed_after_still_applying(tmp_path)
    scene.clock.shift(seconds=REASSERT_GAP_S)
    assert st.api.heal(Stale()).reasserted == ()
    assert _restarts(scene) == 1


# ── снятие ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("code, why", [("busy", "script"), ("unavailable", "connect")])
def test_a_transaction_that_touched_nothing_leaves_no_debt(tmp_path, code, why):
    scene = Scene()
    scene.fail("link.gw_env_put", refusal("link.gw_env_put", code, why, ""))
    st, _ = host_stand(tmp_path, scene)
    refused(st.api.apply, env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert st.api.heal(Stale()).reasserted == ()
    assert _restarts(scene) == 0


def test_a_transaction_that_touched_nothing_keeps_an_earlier_debt(tmp_path):
    st, scene = _owed_after_still_applying(tmp_path)
    scene.unit = "active"
    scene.fail("link.gw_env_put", refusal("link.gw_env_put", "busy", "script", ""))
    refused(st.api.apply, env_put(ADMIN_IPS=OTHER_ADMIN), None)
    scene.clock.shift(seconds=REASSERT_GAP_S)
    assert st.api.heal(Stale()).reasserted == ("repair",)


@pytest.mark.parametrize("went", [False, True], ids=["reassert_failed", "reasserted"])
def test_a_rollback_keeps_the_debt_only_if_its_reassert_did_not_go(tmp_path, went):
    scene = Scene(link_how="restarted", link_after="none")
    scene.link_age(600)
    if not went:
        scene.reasserts.append(refusal("link.gw_reassert"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why) == ("failed", "no_handshake"), got
    assert st.api.heal(Stale()).reasserted == (), "такт перезапустил юнит сразу после отката"
    scene.clock.shift(seconds=REASSERT_GAP_S)
    assert st.api.heal(Stale()).reasserted == (() if went else ("repair",))
