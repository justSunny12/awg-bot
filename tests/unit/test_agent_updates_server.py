"""Шаг сервера над собой (`agent/updates/self/server.py`) и откат набора с разбором
отката сервера сторожем (`agent/updates/fleet/_rollback.py`).

Тела переехали из прежнего слоя без правки логики; прежние методы набора у
`Services` — переходники. Здесь — порядок, который перенос обязан сохранить:

- своё обновление: `update_pending` записан → архив отдан службе хоста → при
  отказе отметка снята;
- откат сторожем: метка прочитана → ход разобран один раз (в метку дописаны
  `taken` и версия) → факт отката → событие → метка снята только по
  доставке и только та же; недоставленное ждёт в очереди, следующий старт его
  не повторяет и хода второй раз не разбирает, в том числе после перезапуска
  процесса между разбором и доставкой;
- операция договора `on_start` своей установки несёт факт отката с моментом
  метки и метку не снимает; снимает её не-договорный `rolled_told`;
- память процесса (отметка процесса шага) — одна на процесс у любых сборок.

Цена ошибки: метка, снятая до доставки, — администратор без единого слова об
отменённом обновлении; разбор хода на повторе — снятая ступень нового хода;
отметка `update_pending` после отказа службы хоста — ложное «не обновился» на
следующем старте; отметка процесса у каждой сборки своя — шаг, начатый этим же
процессом, признан неудавшимся через секунду после запуска.
"""
from __future__ import annotations

import dataclasses
import json

import pytest

from awgbot.agent.updates.fleet import ops as fleet_ops
from awgbot.agent.updates.model import FleetFact, FleetOut, Reason
from awgbot.agent.updates.self import _step
from awgbot.agent.updates.self import server as step_mod
from awgbot.domain.fleet import server as fleet_server
from awgbot.domain.fleet.words import Words
from awgbot.domain.services import Services, agentports_updates_fleet
from awgbot.domain.selfupdate import marks
from awgbot.proto import events as ev
from tests import eventkit
from tests.unit import _fleet_common as _fc
from tests.unit._fleet_common import rel

fleet = _fc.fleet
pytestmark = pytest.mark.unit

AT = "2026-11-11T11:02:30+03:00"


def _mark(fleet, at: str = AT, **extra) -> None:
    (fleet.tmp / "update-rolled-back").write_text(
        json.dumps({"version": "3.5.0", "prev": "3.4.0", "at": at, **extra}), encoding="utf-8")


def _rolled_run(fleet) -> None:
    """Ход до v3.5.0: ступень сервера ушла апдейтеру, сторож вернул прежнюю."""
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1)
    fleet.start()
    fleet.s.fleet_server_act(fleet.tick())
    _mark(fleet)


def _kept(fleet) -> dict:
    return json.loads((fleet.tmp / "update-rolled-back").read_text(encoding="utf-8"))


# ── прежние пути ─────────────────────────────────────────────────────────────

def test_the_prior_paths_give_the_same_objects():
    assert fleet_server.SPAWN_GRACE_S is _step.SPAWN_GRACE_S is step_mod.SPAWN_GRACE_S
    assert fleet_server.STEP_MAX_S is _step.STEP_MAX_S is step_mod.STEP_MAX_S


def test_one_step_per_instance(fleet):
    first = fleet.s.agent.updates_server
    assert first is not None and fleet.s.agent.updates_server is first
    assert Services(fleet.s.db).agent.updates_server is not first


# ── память процесса ──────────────────────────────────────────────────────────

def test_two_assemblies_share_the_process_mark_and_a_patch_reaches_them(fleet, monkeypatch):
    """Отметка процесса — на прежнем пути, одна на процесс: шаг, отмеченный одной
    сборкой, другая считает своим и ждёт его, а не признаёт неудавшимся."""
    one = fleet.s.agent.updates_server
    two = Services(fleet.s.db).agent.updates_server
    assert one.p.memory.proc() == two.p.memory.proc() == fleet_server.PROC
    run: dict = {}
    one.mark(run, "apply", "v3.5.0")
    assert run["server"]["proc"] == fleet_server.PROC and two.wait(run, fleet.s.fleet_tick()) is True
    monkeypatch.setattr(fleet_server, "PROC", "DUMMY")
    assert two.p.memory.proc() == "DUMMY"


# ── своё обновление: отметка ожидания и служба хоста ─────────────────────────

def test_the_pending_mark_is_written_before_the_host_service_gets_the_archive_and_dropped_on_refusal(
        services, core_inproc, monkeypatch):
    """Служба хоста получает архив, когда `update_pending` уже стоит; отказ архива —
    отметка снята, прежний отказ словами пробрасывается."""
    from awgbot.domain.releases import github as ghub
    from awgbot.agent.updates.github import release as ghrel
    monkeypatch.setattr(ghub, "download_asset", lambda release: b"DUMMY-ARCHIVE")
    seen: list[str] = []
    real = core_inproc.call

    def call(method, params=None, **kw):
        if method == "update.apply":
            seen.append(services.db.get_state("update_pending") or "")
        return real(method, params, **kw)
    monkeypatch.setattr(core_inproc, "call", call)
    with pytest.raises(ghrel.UpdateError):
        services.apply_update(rel("v9.9.9", both=True), hold="c0ffee11")
    assert seen == ["v9.9.9"], "архив ушёл службе хоста раньше отметки ожидания"
    assert services.db.get_state("update_pending") == ""


# ── откат сторожем: порядок ──────────────────────────────────────────────────

class _Marks:
    """Метки прежнего пути с журналом вызовов."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.real = agentports_updates_fleet._Marks()

    def __getattr__(self, name):
        def call(*a):
            self.calls.append(name)
            return getattr(self.real, name)(*a)
        return call


def _recording(fleet) -> tuple[fleet_ops.Fleet, _Marks]:
    rec = _Marks()
    part = fleet.s.agent.fleet
    return fleet_ops.Fleet(fleet.s.db._kernel, clock=part.clock, ports=dataclasses.replace(part.p, marks=rec)), rec


def test_the_mark_is_read_then_taken_before_the_run_is_rolled_back_and_dropped_only_when_told(fleet):
    _rolled_run(fleet)
    part, rec = _recording(fleet)
    out = part.rolled()
    assert rec.calls == ["rolled_mark", "rolled_minutes", "rolled_mark_take"], rec.calls
    assert fleet.run()["state"] == "rolled_back" and _kept(fleet)["taken"] is True
    assert out.facts == [FleetFact(kind="server_rolled_back", version="v3.5.0", prev="3.4.0", minutes=None,
                                   mark=AT)]
    assert (fleet.tmp / "update-rolled-back").exists(), "метка снята до доставки"
    part.rolled_told(AT)
    assert rec.calls[-1] == "drop_rolled_mark" and not (fleet.tmp / "update-rolled-back").exists()


def test_a_repeat_after_a_restart_between_parse_and_delivery_says_the_same_and_leaves_the_run(fleet):
    """Разобрал один процесс, доставить не успел; новый процесс (другой экземпляр и
    отметка процесса) повторяет тот же текст, ход не трогает; доставка снимает метку."""
    _rolled_run(fleet)
    fleet.s.fleet_on_start()
    [first] = eventkit.queued(fleet.s, ev.evt_softwareUpdate_rolled_back)
    fleet.start()                                         # администратор начал новый ход
    before = fleet.run()
    fleet.server("3.4.0")
    again = Services(fleet.s.db).fleet_on_start()
    assert eventkit.queued(fleet.s, ev.evt_softwareUpdate_rolled_back) == [first], "повтор — вторым событием"
    assert fleet.run() == before and again.server == ""
    assert eventkit.ack(fleet.s, first)
    assert not (fleet.tmp / "update-rolled-back").exists()


def test_the_event_from_the_fact_carries_the_versions_the_window_and_the_mark(fleet):
    _rolled_run(fleet)
    assert fleet.s.fleet_on_start().notes == []
    assert eventkit.said(fleet.s) == [(ev.evt_softwareUpdate_rolled_back, "", "admin", 0)]
    [event] = eventkit.queued(fleet.s)
    assert event.urgency == "silent"
    assert event.fields == {"version": "3.5.0", "prev": "3.4.0", "window": marks.guard_minutes() * 60, "mark": AT}


def test_a_mark_without_a_run_names_its_version(fleet):
    _mark(fleet, minutes=4)
    out = fleet.s.agent.fleet.rolled()
    assert out.facts == [FleetFact(kind="server_rolled_back", version="3.5.0", prev="3.4.0", minutes=4, mark=AT)]
    assert fleet.run() == {} and _kept(fleet)["tag"] == "3.5.0"


def test_delivery_of_the_first_leaves_the_mark_of_the_next_rollback(fleet):
    _rolled_run(fleet)
    told = fleet.s.agent.fleet.rolled_told
    fleet.s.agent.fleet.rolled()
    _mark(fleet, at="LATER")
    told(AT)
    assert _kept(fleet)["at"] == "LATER" and fleet.s.fleet_rolled_pending()


def test_a_broken_mark_gives_no_fact_and_stays(fleet):
    (fleet.tmp / "update-rolled-back").write_text("{", encoding="utf-8")
    assert fleet.s.agent.fleet.rolled().facts == [] and not fleet.s.agent.fleet.rolled_pending()
    assert (fleet.tmp / "update-rolled-back").exists()


# ── договор: старт своей установки ───────────────────────────────────────────

def test_the_start_of_the_contract_carries_the_fact_and_keeps_the_mark(fleet):
    _rolled_run(fleet)
    own = fleet.s.agent.updates_self
    got = own.on_start()
    assert isinstance(got.fleet, FleetOut) and got.fleet.live is True
    assert got.fleet.facts == [FleetFact(kind="server_rolled_back", version="v3.5.0", prev="3.4.0", minutes=None,
                                         mark=AT)]
    assert own.on_start().fleet.facts == got.fleet.facts, "факт не повторился, пока о нём не сказано"
    assert fleet.run()["state"] == "rolled_back"
    fleet.s.agent.fleet.rolled_told(AT)
    assert own.on_start().fleet.facts == []


def test_the_module_of_the_instance_takes_the_fleet_start_too(fleet):
    from awgbot.domain.services import agentwire
    _rolled_run(fleet)
    assert [f.kind for f in agentwire.build(fleet.s).updates_self.on_start().fleet.facts] == ["server_rolled_back"]


def test_the_gateway_has_no_fleet_start(tmp_path):
    from awgbot.domain.gateway import GatewayServices
    from awgbot.domain.services import agentports_updates_self
    from awgbot.infra.db import Database
    d = Database(str(tmp_path / "gw.db"))
    d.init_schema()
    try:
        gw = GatewayServices(d)
        assert agentports_updates_self.ports(gw).fleet is None and gw.agent.updates_self.p.fleet is None
    finally:
        d.close()


# ── шаг сервера: причины словами хода ────────────────────────────────────────

def test_a_step_that_did_not_start_rolls_back_with_its_words_and_cancels_the_pause_first(fleet, monkeypatch):
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1)
    fleet.start()
    order: list[str] = []
    monkeypatch.setattr(fleet.s, "reserve_quorum_pause_cancel_sync", lambda: order.append("pause"), raising=False)

    def boom(release, hold=""):
        order.append("apply")
        raise RuntimeError("DUMMY-NET")
    monkeypatch.setattr(fleet.s, "apply_update", boom)
    fleet.s.fleet_server_act(fleet.tick())
    # отказ не договора — код `internal`, как его отдал бы провод; слова исключения — в журнале шага
    assert order == ["apply", "pause"] and fleet.run()["reason"] == {
        "why": "server_apply_failed", "detail": "internal", "data": {"said": "DUMMY-NET"}}
    assert fleet.run()["state"] == "rolled_back" and "server" not in fleet.run()


@pytest.mark.parametrize("held, why", [("away", "server_held_away"), ("hosting", "server_held_guest")])
def test_a_revert_held_by_the_pair_keeps_the_server_with_the_reason(fleet, monkeypatch, held, why):
    run = {"state": "rolling_back", "steps": [["main", "v3.5.0"]], "undo": 0, "tag": "v3.5.0"}
    fleet.s.fleet_run_set(run)
    monkeypatch.setattr(fleet.s, "reserve_away", lambda: held == "away", raising=False)
    monkeypatch.setattr(fleet.s, "reserve_hosting", lambda: held == "hosting", raising=False)
    monkeypatch.setattr(fleet.s, "reserve_peer_name", lambda: "Beta", raising=False)
    fleet.s.fleet_server_act(fleet_ops.Out(server="revert"))
    got = fleet.run()
    assert got["revert_failed"] == ["main"] and got["reason_main"] == {"why": why, "peer": "Beta"}
    assert Words().stored(got["reason_main"]) == Words().reason(Reason(why=why, peer="Beta"))
    assert fleet.spawned == [], "откат ушёл службе хоста"


def test_no_previous_version_is_the_no_prev_words_and_no_revert(fleet):
    fleet.s.fleet_run_set({"state": "rolling_back", "steps": [], "undo": 0, "tag": "v3.5.0"})
    fleet.revert_rc = 2
    fleet.s.fleet_server_act(fleet_ops.Out(server="revert"))
    assert fleet.run()["reason_main"] == {"why": "server_no_prev"} and fleet.spawned == []


def test_a_late_step_is_the_late_words(fleet):
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.start()
    fleet.s.fleet_server_act(fleet.tick())
    fleet.now_shift(_step.STEP_MAX_S + 1)
    fleet.server("3.4.0")
    fleet.tick()
    assert fleet.run()["reason"] == {"why": "server_step_late"}


def test_an_armed_guard_waits(fleet):
    fleet.guard(True)
    step = fleet.s.agent.updates_server
    assert step.wait({}, fleet_ops.Out()) is True and step.settled() is False
    fleet.guard(False)
    assert step.wait({}, fleet_ops.Out()) is False and step.settled() is True


def test_patches_of_the_marks_reach_the_step(fleet, monkeypatch):
    step = fleet.s.agent.updates_server
    monkeypatch.setattr(marks, "guard_armed", lambda data_dir=None: True)
    assert step.settled() is False
    monkeypatch.setattr(marks, "guard_armed", lambda data_dir=None: False)
    run = {"server": {"kind": "apply", "want": "v3.5.0", "proc": "other", "at": fleet.s.agent.fleet.clock.moment()}}
    monkeypatch.setattr(marks, "install_busy", lambda: True)
    assert step.wait(run, fleet_ops.Out()) is True, "установщик занят — ждём"


def test_the_step_reads_the_run_the_way_the_fleet_does(fleet, monkeypatch):
    """Шаг читает ход тем же шагом прежнего слоя, что и набор: отказ, стоящий на нём у гостевого
    экземпляра, останавливает и шаг сервера, а подмена хода на экземпляре доходит до шага."""
    step = fleet.s.agent.updates_server

    class Refused(Exception):
        pass

    def refuse():
        raise Refused

    monkeypatch.setattr(fleet.s, "fleet_run", refuse, raising=False)
    with pytest.raises(Refused):
        step.p.fleet.run()
    monkeypatch.setattr(fleet.s, "fleet_run", lambda: {"DUMMY": 1}, raising=False)
    assert step.p.fleet.run() == {"DUMMY": 1}
