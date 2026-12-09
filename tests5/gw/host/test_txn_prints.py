"""Отпечатки стоящих конфигов линка и аплинка в фактах такта (`Plumbing.link_print`, `.uplink_print`): обход
считает их одним чтением каждого конфига, транзакция, сменившая конфиг, правит их сама.

Цена ошибки: снимок берёт отпечатки из фактов такта — после применения документа он до следующего такта вёз бы
прежний, и сервер слал бы документ ещё раз; отпечаток, посчитанный транзакцией не тем правилом, что обходом, —
дребезг: такт перезаписывает его другим, и сервер видит то расхождение, то согласие; прежний отпечаток при
неизвестном исходе — сервер считает доехавшим то, что, может быть, не встало, или наоборот.
"""
from __future__ import annotations

import sqlite3
from typing import Any

from awgbot.agent.gw.host.store import Store
from awgbot.agent.wire.gwchan import prints
from awgbot.agent.wire.gwchan.doc import UplinkConf

from ._make import (ADMIN, LINK_MOVED, LINK_TEXT, NEW_PUB, UPLINK_NEW, UPLINK_PUB, UPLINK_TEXT, Scene, env_put,
                    host_stand, link_conf, ran, refusal, uplink_conf)

NEW_ADMIN = "198.51.100.70"


def _tick(st: Any) -> None:
    st.api.observed(st.api.probe())


def _seen(st: Any) -> Any:
    return st.api.plumbing()


def _uplink_print(text: str, pub: str, prev: str = "") -> str:
    return prints.uplink_print(UplinkConf(conf=text, pubkey=pub, prev_pubkey=prev))


def _ticked(tmp_path: Any, scene: Scene | None = None) -> tuple[Any, Scene]:
    st, scene = host_stand(tmp_path, scene)
    _tick(st)
    return st, scene


# ── обход ────────────────────────────────────────────────────────────────────
def test_the_probe_names_the_uplink_print_by_one_read_of_its_conf(tmp_path):
    st, scene = host_stand(tmp_path)
    p = st.api.probe().plumbing
    assert p.uplink_print == _uplink_print(UPLINK_TEXT, UPLINK_PUB)
    assert [c for c in scene.calls("link.gw_link_get") if c["kind"] == "uplink"] == [{"kind": "uplink"}], \
        "конфиг аплинка за обход читается не один раз"


def test_no_uplink_conf_is_an_empty_uplink_print(tmp_path):
    scene = Scene()
    scene.uplink = None
    st, _ = host_stand(tmp_path, scene)
    assert st.api.probe().plumbing.uplink_print == ""


def test_an_unread_uplink_conf_is_not_an_empty_print(tmp_path):
    scene = Scene()
    scene.fail("link.gw_link_get", refusal("link.gw_link_get", "unavailable", "io", ""))     # первое — аплинк
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe().plumbing
    assert p.uplink_print is None and p.link_print == prints.link_print(LINK_TEXT), p


def test_unread_unit_lines_make_the_uplink_print_unknown(tmp_path):
    """Ключи признания — часть отпечатка: строки юнита не прочитаны — «не узнать», а не отпечаток без ключей."""
    scene = Scene()
    scene.fail("link.gw_env", refusal("link.gw_env", "unavailable", "io", ""))
    st, _ = host_stand(tmp_path, scene)
    assert st.api.probe().plumbing.uplink_print is None


# ── транзакция env + link ────────────────────────────────────────────────────
def test_an_applied_link_puts_its_print_into_the_facts_as_the_next_tick_reads_it(tmp_path):
    st, scene = _ticked(tmp_path)
    before = _seen(st).link_print
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert got.state == "ok" and "link" in got.changed, got
    after = _seen(st).link_print
    assert after == prints.link_print(LINK_MOVED) and after != before, "после применения в фактах прежний отпечаток"
    _tick(st)
    assert _seen(st).link_print == after, "отпечаток транзакции и обхода расходятся — дребезг"


def test_an_unknown_link_outcome_makes_the_print_unknown(tmp_path):
    st, scene = _ticked(tmp_path)
    scene.link_runs.append(refusal("link.gw_link_apply", "timeout", "", ""))
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert (got.state, got.why) == ("retry", "unknown"), got
    assert _seen(st).link_print is None, "после неизвестного исхода в фактах прежний отпечаток"


def test_an_unknown_unit_write_makes_the_print_unknown(tmp_path):
    st, scene = _ticked(tmp_path)
    scene.fail("link.gw_env_put", refusal("link.gw_env_put", "timeout", "", ""))
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert (got.state, got.why) == ("retry", "unknown"), got
    assert _seen(st).link_print is None


def test_a_rollback_that_did_not_bring_the_link_back_makes_the_print_unknown(tmp_path):
    st, scene = _ticked(tmp_path)
    scene.link_runs += [ran("failed", why="conf_rejected", text="DUMMY"), ran("failed", why="restore", text="DUMMY")]
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert got.state == "failed" and got.back in ("link_restore", "unit_link_restore"), got
    assert _seen(st).link_print is None


def test_a_rolled_back_link_keeps_the_print(tmp_path):
    st, scene = _ticked(tmp_path)
    scene.link_runs.append(ran("failed", why="conf_rejected", text="DUMMY"))
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert (got.state, got.back) == ("failed", ""), got
    assert _seen(st).link_print == prints.link_print(LINK_TEXT)


def test_a_link_the_host_never_ran_keeps_the_print(tmp_path):
    st, scene = _ticked(tmp_path)
    scene.link_runs.append(refusal("link.gw_link_apply", "invalid", "conf", ""))
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert (got.state, got.why) == ("failed", "link_not_run"), got
    assert _seen(st).link_print == prints.link_print(LINK_TEXT)


def test_a_repeat_settling_the_debt_makes_the_print_unknown(tmp_path):
    """Повтор того же документа при долге отвечает `ok` без изменений: конфиг линка мог лечь прошлым вызовом, чей
    ответ потерян, — отпечаток «не узнать» до следующего обхода."""
    scene = Scene()
    scene.reasserts.append(refusal("link.gw_reassert", "timeout", "unit", ""))
    scene.on("link.gw_reassert", lambda **_: setattr(scene, "unit", "activating"))
    st, _ = _ticked(tmp_path, scene)
    first = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert (first.state, first.why) == ("retry", "still_applying") and "link" in first.changed, first
    assert _seen(st).link_print == prints.link_print(LINK_MOVED), "вставший конфиг линка не в фактах"
    scene.unit = "active"
    _tick(st)
    again = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert (again.state, again.changed) == ("ok", ()), again
    assert _seen(st).link_print is None


def test_an_unchanged_document_without_a_debt_keeps_the_print(tmp_path):
    st, _ = _ticked(tmp_path)
    got = st.api.apply(env_put(ADMIN_IPS=ADMIN), link_conf(LINK_TEXT))
    assert (got.state, got.changed) == ("ok", ()), got
    assert _seen(st).link_print == prints.link_print(LINK_TEXT)


def test_a_print_the_base_did_not_take_leaves_the_outcome(tmp_path, monkeypatch):
    """На хосте всё уже сделано: отказ записи фактов — не отказ транзакции; прежний отпечаток поправит такт."""
    st, _ = _ticked(tmp_path)

    def refuse(self: Store, seen: Any) -> None:
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(Store, "seen_put", refuse)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    monkeypatch.undo()
    assert got.state == "ok" and "link" in got.changed, got
    assert _seen(st).link_print == prints.link_print(LINK_TEXT)


# ── смена конфига линка ──────────────────────────────────────────────────────
def test_a_switched_link_puts_its_print_into_the_facts(tmp_path):
    st, _ = _ticked(tmp_path)
    assert st.api.link_switch(link_conf(LINK_MOVED)).state == "ok"
    after = _seen(st).link_print
    assert after == prints.link_print(LINK_MOVED)
    _tick(st)
    assert _seen(st).link_print == after


def test_an_unknown_switch_makes_the_print_unknown(tmp_path):
    st, scene = _ticked(tmp_path)
    scene.link_runs.append(refusal("link.gw_link_apply", "timeout", "", ""))
    assert st.api.link_switch(link_conf(LINK_MOVED)).why == "unknown"
    assert _seen(st).link_print is None


# ── аплинк ───────────────────────────────────────────────────────────────────
def test_an_applied_uplink_puts_its_print_into_the_facts_as_the_next_tick_reads_it(tmp_path):
    st, _ = _ticked(tmp_path)
    before = _seen(st).uplink_print
    assert st.api.uplink_put(uplink_conf()).state == "applied"
    after = _seen(st).uplink_print
    assert after == _uplink_print(UPLINK_NEW, NEW_PUB, UPLINK_PUB) and after != before
    _tick(st)
    assert _seen(st).uplink_print == after, "отпечаток транзакции и обхода расходятся — дребезг"


def test_new_recognition_keys_put_their_print_into_the_facts(tmp_path):
    st, _ = _ticked(tmp_path)
    assert st.api.uplink_keys_put(uplink_conf(UPLINK_TEXT, NEW_PUB, UPLINK_PUB)).state == "applied"
    after = _seen(st).uplink_print
    assert after == _uplink_print(UPLINK_TEXT, NEW_PUB, UPLINK_PUB)
    _tick(st)
    assert _seen(st).uplink_print == after


def test_a_revert_that_failed_makes_the_uplink_print_unknown(tmp_path):
    scene = Scene(uplink_after="none")
    scene.uplink_age(600)
    scene.ends.append(ran("refused", why="uplink_down_prev", text="DUMMY"))
    st, _ = _ticked(tmp_path, scene)
    assert st.api.uplink_put(uplink_conf()).state == "revert_failed"
    assert _seen(st).uplink_print is None


def test_a_reverted_uplink_keeps_the_print(tmp_path):
    scene = Scene(uplink_after="none")
    scene.uplink_age(600)
    st, _ = _ticked(tmp_path, scene)
    before = _seen(st).uplink_print
    assert st.api.uplink_put(uplink_conf()).state == "reverted"
    assert _seen(st).uplink_print == before is not None


def test_an_executed_recover_makes_the_uplink_print_unknown(tmp_path):
    scene = Scene(uplink_after="none")
    scene.uplink_age(600)
    scene.ends.append(refusal("link.gw_uplink_end", "busy", "script", ""))
    st, _ = host_stand(tmp_path, scene)
    assert st.api.uplink_put(uplink_conf()).state == "revert_pending"
    _tick(st)
    assert _seen(st).uplink_print is not None
    assert st.api.uplink_recover() is not None
    assert _seen(st).uplink_print is None
