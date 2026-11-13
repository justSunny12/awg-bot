"""Набор обновлений: причины остановки, ожидания и отката рождаются и хранятся
кодом с данными, слова строит край в момент показа.

Ход (`reason`, `reason_main`), состояние шлюза (`error`) и память ожидания хода
держат код (`{"why": …, данные}`); живое сообщение, раздел и карточка получают от
прежних методов те же слова, что прежде (функция слов по коду). Строка в поле
причины — значение прежнего вида (ход переживает обновление самого сервера):
показывается как есть и уходит договору прежним переводом слов в код. Текст
продукта здесь не цитируется: слова сверяются с функцией слов.
"""
from __future__ import annotations

import pytest

from awgbot.agent.updates.model import Reason, Wait
from awgbot.bot.texts import fleet as ft
from awgbot.common import config
from awgbot.domain.fleet import order as fleet_order
from awgbot.domain.fleet.words import Words
from awgbot.domain.notices import fleet as notes_
from awgbot.domain.services.reserve import compat_after
from tests.unit import _fleet_common as _fc
from tests.unit._fleet_common import rel

fleet = _fc.fleet
pytestmark = pytest.mark.unit

W = Words()


@pytest.fixture(autouse=True)
def _fresh_notes(monkeypatch):
    monkeypatch.setattr(fleet_order, "_WAIT_NOTED", {})


def _part(fleet):
    return fleet.s.agent.fleet


def _three(fleet):
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1)
    fleet.slot(2)
    fleet.active(1)
    fleet.start()
    fleet.finish_server(fleet.tick(), "3.5.0")


# ── ожидание хода: память — кодом, план — данными, бот — словами ─────────────

def test_an_unread_release_list_is_a_wait_code_in_memory_and_words_for_the_bot(fleet):
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1, "3.4.0")
    assert fleet.start() == ""
    fleet.s.agent.updates_self.store([], {})
    fleet.tick()
    rid = fleet.run()["id"]
    assert fleet_order._WAIT_NOTED[rid] == {"why": "releases"}
    assert _part(fleet).run_plan()["wait"] == {"why": "releases"}, "план модуля — данными"
    assert fleet.s.fleet_run_plan()["wait"] == W.wait({"why": "releases"}) != ""
    assert _part(fleet).fleet_plan().wait == Wait(why="releases")


def test_a_foreign_command_is_a_wait_code_with_the_slot_name_and_target(fleet):
    fleet.mp.setattr(config, "INSTALLED_VERSION", "4.0.0")
    fleet.releases(rel("v3.4.0", both=True), rel("v4.0.0", both=True), rel("v4.0.1", both=True))
    fleet.slot(1, "3.4.0")
    fleet.s.agent.fleet.slot_set(1, {"id": "c0ffee11", "run": "", "target": "v4.0.0", "prev": "v3.4.0", "state": "sent",
                               "step": "", "error": "", "why": "catchup", "hold": False,
                               "at": fleet_order._now_iso(), "digest": "", "tries": 0})
    assert fleet.start("v4.0.1") == ""
    fleet.tick()
    code = fleet_order._WAIT_NOTED[fleet.run()["id"]]
    name = fleet.s._gw_name(fleet.s.db.gateway(1))
    assert code == {"why": "outside", "slot": 1, "name": name, "target": "v4.0.0"}
    plan = fleet.s.fleet_run_plan()
    assert plan["wait"] == W.wait(code) and name in plan["wait"]
    assert _part(fleet).fleet_plan("v4.0.1").wait == Wait(why="outside", slot=1, target="v4.0.0")


def test_no_wait_is_an_empty_code_and_no_words(fleet):
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1, "3.4.0")
    fleet.start()
    fleet.tick()
    assert fleet_order._WAIT_NOTED[fleet.run()["id"]] == {}
    assert fleet.s.fleet_run_plan()["wait"] == "" and _part(fleet).fleet_plan().wait is None


# ── причины хода и шлюза — кодом в состоянии ────────────────────────────────

def test_a_gateway_failure_keeps_its_words_as_data_of_the_gateway_code(fleet):
    _three(fleet)
    fleet.tick()
    fleet.ack(2, "failed", error="E-NET   down")
    assert fleet.st(2)["error"] == {"why": "gateway", "detail": "E-NET down"}
    assert fleet.run()["reason"] == {"why": "gateway", "detail": "E-NET down"} and fleet.run()["failed_on"] == 2
    run = _part(fleet).fleet_plan().run
    assert run is not None and run.reason == Reason(why="gateway", detail="E-NET down")
    text = ft.fleet_live(fleet.s.fleet_run_plan())
    assert "E-NET down" in text


def test_a_gateway_failure_without_words_is_its_state_word_and_no_stored_error(fleet):
    _three(fleet)
    fleet.tick()
    fleet.ack(2, "refused")
    assert fleet.st(2)["error"] == "" and fleet.run()["reason"] == {"why": "gateway", "detail": "refused"}
    assert _part(fleet).fleet_card(2).row.step.error is None


def test_needs_gw_is_its_code_and_its_words_on_the_screen(fleet):
    """Выпуск сервера требует агентов новее, чем есть в выпуске для шлюзов: ход
    откатывается с кодом `needs_gw`."""
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", main={"requires": "3.4.0", "needs_gw": "3.5.0"}))
    fleet.slot(1, "3.4.0")
    assert fleet.start("v3.5.0") == ""
    fleet.tick()
    run = fleet.run()
    assert run["state"] in ("rolling_back", "rolled_back") and run["failed_on"] == "main"
    assert run["reason"] == {"why": "needs_gw"}
    assert fleet.s.fleet_run_plan()["run"]["reason"] == W.reason(Reason(why="needs_gw"))


def test_the_guard_rollback_keeps_the_window_as_data(fleet):
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1)
    fleet.start()
    fleet.s.fleet_server_act(fleet.tick())
    import json
    (fleet.tmp / "update-rolled-back").write_text(
        json.dumps({"version": "3.5.0", "prev": "3.4.0", "at": "2026-11-12T10:00:00+00:00", "minutes": 7}),
        encoding="utf-8")
    fleet.s.fleet_on_start()
    assert fleet.run()["reason"] == {"why": "server_silent", "minutes": 7}
    assert fleet.s.fleet_run_plan()["run"]["reason"] == notes_.server_silent(7)


def test_a_server_that_did_not_come_back_is_its_code_in_reason_main(fleet):
    fleet.s.fleet_run_set({"id": "a1", "state": "rolling_back", "steps": [["main", "v3.5.0"]], "undo": 0,
                           "tag": "v3.5.0", "prev": "v3.4.0", "main_undone": True,
                           "server": {"kind": "revert", "want": "v3.3.0", "proc": "other",
                                      "at": "2026-01-01T00:00:00+00:00"}})
    fleet.tick()
    run = fleet.run()
    assert run["reason_main"] == {"why": "server_not_back"} and run["revert_failed"] == ["main"]
    assert fleet.s.fleet_run_plan()["run"]["reason_main"] == W.reason(Reason(why="server_not_back"))
    assert _part(fleet).fleet_plan().run.reason_main == Reason(why="server_not_back")


# ── пара после перехода: данными в плане, словами у прежнего метода ─────────

def test_what_stops_working_in_the_pair_is_data_in_the_plan_and_the_prior_words_for_the_bot(fleet, monkeypatch):
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1, "3.4.0")
    shift = {"out": True, "in": False, "line": False, "back": False, "name": "Beta", "version": "3.5.0",
             "floor": "3.5.0", "peer_version": "3.4.0", "peer_floor": "3.4.0"}
    monkeypatch.setattr(fleet.s, "reserve_after_version", lambda tag, floor: dict(shift), raising=False)
    tgt = fleet.s.agent.fleet.release_of("v3.5.0")
    assert _part(fleet).plan(tgt)["pair_after"] == shift
    assert fleet.s.fleet_plan(tgt)["pair_after"] == compat_after.text(shift)
    assert _part(fleet).fleet_plan("v3.5.0").pair_after is not None
    monkeypatch.setattr(fleet.s, "reserve_after_version", lambda tag, floor: {}, raising=False)
    assert _part(fleet).plan(tgt)["pair_after"] == {} and fleet.s.fleet_plan(tgt)["pair_after"] == ""


# ── значение прежнего вида ───────────────────────────────────────────────────

@pytest.mark.parametrize("reason", [
    Reason(why="gw_no_answer"), Reason(why="server_silent", minutes=7),
    Reason(why="server_held_away", peer="Beta"), Reason(why="server_step_late"),
])
def test_a_reason_stored_as_words_is_shown_as_is_and_read_as_its_code(fleet, reason):
    words = W.reason(reason)
    fleet.s.fleet_run_set({"id": "a1", "tag": "v3.5.0", "prev": "v3.4.0", "state": "rolled_back",
                           "steps": [["main", "v3.5.0"]], "undo": 0, "failed_on": "main", "reason": words,
                           "revert_failed": [], "reason_main": words})
    assert fleet.s.fleet_run_plan()["run"]["reason"] == words, "строка прежнего вида — не как есть"
    run = _part(fleet).fleet_plan().run
    assert run is not None and run.reason == reason and run.reason_main == W.reason_of(words, True)


def test_free_words_of_the_prior_form_go_to_the_contract_by_who_failed(fleet):
    fleet.s.fleet_run_set({"id": "a1", "tag": "v3.5.0", "prev": "v3.4.0", "state": "rolled_back", "steps": [],
                           "undo": 0, "failed_on": 1, "reason": "DUMMY words", "revert_failed": []})
    fleet.slot(1)
    fleet.s.agent.fleet.slot_set(1, {"id": "b1", "run": "a1", "state": "failed", "target": "v3.5.0",
                               "error": "DUMMY gw words"})
    assert _part(fleet).fleet_plan().run.reason == Reason(why="gateway", detail="DUMMY words")
    assert _part(fleet).fleet_card(1).row.step.error == Reason(why="gateway", detail="DUMMY gw words")
    assert fleet.s.fleet_card(1)["row"]["upd_state"]["error"] == "DUMMY gw words"


def test_the_edge_words_keep_one_line_and_the_prior_length(fleet):
    assert W.stored({"why": "gateway", "detail": "x" * 400}) == "x" * 300
    assert W.stored({"why": "gateway", "detail": "DUMMY\n  words"}) == "DUMMY words"
    assert W.stored("") == "" and W.stored(None) == "" and W.stored({"why": "nope"}) == ""


def test_prior_callers_naming_the_reason_in_words_keep_working(fleet):
    _three(fleet)
    from awgbot.domain.fleet.order import FleetOut
    fleet.s._fleet_rollback_begin(fleet.run(), FleetOut(), 1, "DUMMY")
    assert fleet.run()["reason"] == {"why": "gateway", "detail": "DUMMY"}


def test_a_prior_caller_naming_the_server_failure_in_words_sees_them_as_is(fleet):
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1)
    fleet.start()
    fleet.tick()
    fleet.s.fleet_server_failed("DUMMY words")
    assert fleet.run()["reason"] == {"why": "server_apply_failed", "detail": "DUMMY words"}
    assert fleet.s.fleet_run_plan()["run"]["reason"] == "DUMMY words"
