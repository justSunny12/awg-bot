"""Шлюз возвращается по слову сервера: номер не своей команды — новая запись возврата (не молчание), версия цели —
установщику; идёт своя команда — «занят» номером сервера, своя идёт дальше; ответ всегда несёт номер сервера;
запись возврата, перенесённая в возвращённую базу, — «вернулся» новым процессом, а не «не обновился». Порт уборки
снимка: можно только при открытой сессии и сервере не ниже.

Цена ошибки: сервер ждёт ответа на чужой номер до срока и пишет «не вернулся»; шлюз бросает свою установку ради
возврата; возвращённая база со ступенью `applying` говорит серверу `rolled_back`; снимок убран, пока сервер ниже
шлюза, — шлюзу нечем вернуться вслед за ним.
"""
from __future__ import annotations

from awgbot.agent.gw.channel.model import State
from awgbot.agent.gw.upd import serves as upd_serves
from awgbot.proto.errors import ApiError

from ._make import FAILED, LINE, REVERTED, SERVER, STAND, TARGET_V, UPD_ID, UPD_ID2, applied, installed_as, \
    restart, server_word

LOWER = "4.9.0"                                     # ниже цели возврата: источник — снимок старше её


def _back(w, uid: str = UPD_ID2, to: str = LINE) -> None:
    w.p.word("upd_revert", server_word("upd_revert", {"id": uid, "to": "v" + to}))


def test_a_revert_with_a_stranger_number_starts_a_new_record_and_names_the_version(w):
    _back(w)
    assert [dict(c) for c in w.scene.updates.calls_of("revert")] == [{"to": LINE}], "версия не дошла до установщика"
    assert [dict(c) for c in w.scene.updates.calls_of("revert_ready")] == [{"to": LINE}]
    got = w.p.api.state()
    assert (got.state, got.prev) == ("reverting", STAND)


def test_the_moved_record_is_reverted_by_the_new_process_with_the_number_of_the_server(w):
    _back(w)
    installed_as(w.mp, w.scene, LINE)
    p2 = restart(w.st, w.scene, w.p)
    p2.part.opened(SERVER)
    assert p2.until(lambda: bool(w.scene.acks(UPD_ID2)) and w.scene.acks(UPD_ID2)[-1][1] == "reverted")
    assert len(w.st.events.of(REVERTED)) == 1 and w.st.events.of(FAILED) == []
    p2.halt()


def test_a_moved_record_on_another_version_is_revert_failed(w):
    _back(w)
    p2 = restart(w.st, w.scene, w.p)                    # установщик не вернул: версия прежняя
    p2.part.opened(SERVER)
    assert p2.until(lambda: bool(w.scene.acks(UPD_ID2)))
    assert w.scene.acks(UPD_ID2)[-1][1:] == ("revert_failed", "revert")
    assert w.st.events.of(REVERTED) == [] and w.st.events.of(FAILED) == []
    p2.halt()


def test_a_revert_while_its_own_command_runs_is_busy_under_the_number_of_the_server(w):
    applied(w.st, w.scene, w.p)
    _back(w)
    assert w.scene.acks(UPD_ID2) == [(UPD_ID2, "revert_failed", "busy")]
    assert w.scene.updates.calls_of("revert") == [], "своя команда брошена ради возврата"
    got = w.p.api.state()
    assert (got.state, got.target) == ("applying", TARGET_V)
    assert all(b["id"] == UPD_ID for b in w.scene.ack_bodies() if b["id"] != UPD_ID2)


def test_nothing_to_return_to_is_revert_failed_with_the_number_of_the_server(w):
    w.scene.ready = False
    _back(w)
    assert w.scene.acks(UPD_ID2) == [(UPD_ID2, "revert_failed", "revert")]
    assert w.scene.updates.calls_of("revert") == []


def test_a_revert_to_a_version_above_the_installed_is_revert_failed_without_the_installer(w):
    """Установлена версия ниже названной: возвращаться не на что — итог «не вернулся», установщик не спрошен."""
    _back(w, to=TARGET_V)
    assert w.scene.acks(UPD_ID2) == [(UPD_ID2, "revert_failed", "revert")]
    assert w.scene.updates.calls_of("revert_ready") == [] and w.scene.updates.calls_of("revert") == []


# ── порт уборки снимка ───────────────────────────────────────────────────────

def _gate(w, *, online: bool = True, server: str | None = STAND, fail: bool = False) -> str:
    def state() -> State:
        if fail:
            raise ApiError("unavailable", {"via": "core"})
        return State(online=online, since=None, joining=False, need=None, need_here=False)
    w.scene.channel.reset("state").answer_with("state", state)
    w.scene.channel.reset("server").answer_with("server", lambda: SERVER.__class__(
        **{**SERVER.__dict__, "version": server}))
    return upd_serves.SweepGate(w.p.api).gate()


def test_the_sweep_gate_says_yes_only_in_a_session_with_a_server_not_below(w):
    assert _gate(w) == "yes"
    assert _gate(w, server=TARGET_V) == "yes"
    assert _gate(w, server=LINE) == "behind"
    assert _gate(w, online=False) == "offline"
    assert _gate(w, server=None) == "unknown"
    assert _gate(w, fail=True) == "unknown"


# ── занятая служба хоста и возврат ниже цели ─────────────────────────────────

def _busy(*_a, **_k):
    raise ApiError("busy", {"why": "job"})


def test_a_busy_host_is_busy_to_the_server_not_a_failure(w):
    w.scene.updates.reset("revert_ready").answer_with("revert_ready", _busy)
    _back(w)
    assert w.scene.acks(UPD_ID2) == [(UPD_ID2, "revert_failed", "busy")], "занятость службы хоста стала итогом"
    assert w.st.events.of(FAILED) == []


def test_a_busy_host_on_the_revert_itself_is_busy_too(w):
    w.scene.revert_error = ApiError("busy", {"why": "update"})
    _back(w)
    assert w.scene.acks(UPD_ID2)[-1] == (UPD_ID2, "revert_failed", "busy")


def test_a_return_below_the_target_is_reverted_with_the_version_it_landed_on(w):
    """Источник — снимок старше цели: шлюз ниже сервера, но вернулся; до цели его доведёт догон сервера."""
    _back(w)
    installed_as(w.mp, w.scene, LOWER)
    p2 = restart(w.st, w.scene, w.p)
    p2.part.opened(SERVER)
    assert p2.until(lambda: bool(w.scene.acks(UPD_ID2)))
    assert w.scene.acks(UPD_ID2)[-1] == (UPD_ID2, "reverted", "")
    assert [b["version"] for b in w.scene.ack_bodies() if b["id"] == UPD_ID2][-1] == LOWER
    told = w.st.events.of(REVERTED)
    assert len(told) == 1 and told[0].fields["prev"] == LOWER, "событие назвало цель, а не версию после возврата"
    p2.halt()


def test_a_gateway_only_release_keeps_no_snapshot_against_a_server_of_its_line(w):
    installed_as(w.mp, w.scene, STAND + ".1")
    assert _gate(w) == "yes", "выпуск только для шлюзов держит снимок при сервере своей линии"
    assert _gate(w, server=LINE) == "behind"
