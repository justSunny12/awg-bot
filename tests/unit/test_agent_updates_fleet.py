"""Набор обновлений — частью модуля обновлений агента (`agent/updates/fleet`).

Тела хода переехали из прежнего слоя без правки логики; прежние методы набора
у `Services` — переходники над ними, уведомления прежний слой строит из фактов
модуля прежними функциями текста. Здесь — то, что перенос обязан сохранить и что
добавил договор:

- память процесса набора (замок такта, момент запуска, записанные причины
  ожидания) одна на процесс: вторая сборка агента над той же базой видит тот же
  замок и ту же отметку;
- прежние пути — те же объекты, подмены на прежнем пути и на экземпляре доходят
  до тела;
- операции договора отвечают типами договора: команды шлюзам, факты вместо
  уведомлений, причины кодами, отказы — `failed{why}`;
- событие из факта — тот же текст (шаблоном) и те же признаки, что строил прежний код.
"""
from __future__ import annotations

import datetime
import random
import threading

import pytest

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.updates.fleet import _common, _outside, _plan, ops
from awgbot.agent.updates.model import (Ack, FleetCard, FleetFact, FleetOut, FleetPlan, Reason, RunProgress, Send,
                                        UpdBody, Wait)
from awgbot.common import config
from awgbot.domain.fleet import order as fleet_order
from awgbot.domain.fleet import outside as fleet_outside
from awgbot.domain.fleet import plan as fleet_plan
from awgbot.domain.fleet import state as fleet_state
from awgbot.domain.fleet.words import Words
from awgbot.domain.notices import fleet as notes_
from awgbot.domain.services import Services, agentwire
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.util import timeutil
from tests import eventkit
from tests.unit import _fleet_common as _fc
from tests.unit._fleet_common import rel

fleet = _fc.fleet
pytestmark = pytest.mark.unit

BOTH = {"requires": "3.4.0"}


def _why(e: pytest.ExceptionInfo) -> object:
    assert e.value.name == "failed", e.value
    return e.value.data.get("why")


def _part(fleet) -> ops.Fleet:
    part = fleet.s.agent.fleet
    assert isinstance(part, ops.Fleet)
    return part


def _foreign_command(fleet):
    """Сервер AWG на 4.0.0; слот 1 на 3.4.0 выполняет догон до v4.0.0 (команда вне
    хода в пути); администратор начал ход до v4.0.1 — ход ждёт итога чужой команды."""
    fleet.mp.setattr(config, "INSTALLED_VERSION", "4.0.0")
    fleet.releases(rel("v3.4.0", both=True), rel("v4.0.0", both=True), rel("v4.0.1", both=True))
    fleet.slot(1, "3.4.0")
    fleet.s.agent.fleet.slot_set(1, {"id": "c0ffee11", "run": "", "target": "v4.0.0", "prev": "v3.4.0",
                               "state": "sent", "step": "", "error": "", "why": "catchup", "hold": False,
                               "at": fleet_order._now_iso(), "digest": "", "tries": 0})
    assert fleet.start("v4.0.1") == ""


def _behind(fleet):
    """Ход зафиксирован без шлюза 1 (он был не на связи); шлюз вышел на связь."""
    fleet.releases(rel("v3.4.0", both=True), rel("v3.4.1", gw=BOTH))
    fleet.slot(1, online=False)
    fleet.start()
    assert fleet.tick().send == [] and fleet.run()["state"] == "done"
    fleet.mp.setattr(random, "uniform", lambda lo, hi: 1.0)
    fleet.online(1, "3.4.0")


# ── память процесса ──────────────────────────────────────────────────────────

def test_two_assemblies_over_one_base_share_the_lock_and_the_wait_mark(fleet):
    """Память набора — у процесса: такт одной сборки держит замок и для другой, а
    причина ожидания, записанная одной, видна в плане другой (иначе вторая сборка
    дублировала бы строку журнала и показывала бы ход «без причины»)."""
    _foreign_command(fleet)
    first, second = agentwire.build(fleet.s).fleet, Services(fleet.s.db).agent.fleet
    assert first is not second and first.p.memory is not second.p.memory
    assert first.p.memory.lock() is second.p.memory.lock() is fleet_order._LOCK
    assert first.p.memory.started() is second.p.memory.started() is fleet_order._STARTED
    taken = threading.Event()
    free = threading.Event()

    def hold():
        with first.p.memory.lock():
            taken.set()
            free.wait()
    t = threading.Thread(target=hold)
    t.start()
    try:
        assert taken.wait(10)
        assert second.p.memory.lock().acquire(blocking=False) is False, "вторая сборка взяла занятый замок"
    finally:
        free.set()
        t.join(10)
    first.tick()
    noted = second.run_plan()["wait"]
    assert noted and noted == fleet_order._WAIT_NOTED[str(fleet.run()["id"])]
    assert second.fleet_plan("v4.0.1").wait == Wait(why="outside", slot=1, target="v4.0.0")


def test_a_patch_of_the_memory_on_the_prior_path_reaches_the_body(fleet, monkeypatch):
    started = timeutil.now() - datetime.timedelta(hours=1)
    monkeypatch.setattr(fleet_order, "_STARTED", started)
    monkeypatch.setattr(fleet_order, "_WAIT_NOTED", {"x": "y"})
    memory = _part(fleet).p.memory
    assert memory.started() is started and memory.wait_noted() == {"x": "y"}


# ── прежние пути и подмены ───────────────────────────────────────────────────

def test_the_prior_paths_give_the_same_objects():
    assert fleet_order.FleetOut is _common.Out and fleet_order._upd_body is _common.upd_body
    assert (fleet_order.GW_STEP_MAX_S, fleet_order.LOST_AFTER_S) == (_common.GW_STEP_MAX_S, _common.LOST_AFTER_S)
    assert fleet_state.new_id is _common.new_id and fleet_state.IN_FLIGHT is _common.IN_FLIGHT
    assert fleet_state.ACTIVE_RUN is _common.ACTIVE_RUN and fleet_state.RELEASE_KEY == _common.RELEASE_KEY
    assert fleet_plan.role_target is _plan.role_target and fleet_outside.RETRY_S is _outside.RETRY_S


def test_an_instance_patch_of_the_release_list_reaches_the_body(fleet, monkeypatch):
    """Соседи зовут выпуск набора и версию агента в нём, подменив список выпусков на
    экземпляре: тело берёт список тем же прежним методом."""
    fleet.releases(rel("v3.4.0", both=True))
    assert _part(fleet).fleet_release() == "v3.4.0"
    monkeypatch.setattr(fleet.s, "fleet_releases", lambda: None)
    assert _part(fleet).fleet_release() == "" and fleet.s.fleet_gw_target() is None


def test_an_instance_patch_of_the_generation_ceiling_reaches_the_body(fleet, monkeypatch):
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True, gen=2))
    monkeypatch.setattr(fleet.s, "_generation_ceiling", lambda: 1)
    assert fleet.s.fleet_target() is None
    monkeypatch.setattr(fleet.s, "_generation_ceiling", lambda: 2)
    assert fleet.s.fleet_target().tag == "v3.5.0"


def test_the_guest_reads_the_run_through_the_prior_method(fleet, monkeypatch):
    """Ход гостю закрыт перечнем отказов гостя на экземпляре: модуль читает ход тем
    же методом и отказывает там же, где прежний код; договор — кодом `guest`."""
    def refuse():
        raise ServiceError("refused")
    monkeypatch.setattr(fleet.s, "fleet_run", refuse)
    with pytest.raises(ServiceError):
        fleet.s.fleet_running()
    monkeypatch.setattr(config, "GUEST", True)
    assert fleet.s.fleet_progress() is None and _part(fleet).fleet_progress() is None
    for call in (lambda p: p.fleet_running(), lambda p: p.fleet_plan(), lambda p: p.fleet_card(1),
                 lambda p: p.fleet_start("v3.4.0"), lambda p: p.fleet_tick(), lambda p: p.fleet_retry(),
                 lambda p: p.fleet_message_put(1, 2)):
        with pytest.raises(ApiError) as e:
            call(_part(fleet))
        assert _why(e) == "guest"


# ── операции договора ────────────────────────────────────────────────────────

def test_start_refusals_are_codes(fleet, monkeypatch):
    part = _part(fleet)
    with pytest.raises(ApiError) as e:
        part.fleet_start("v3.5.0")
    assert _why(e) == "nothing"
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1)
    with pytest.raises(ApiError) as e:
        part.fleet_start("v9.9.9")
    assert _why(e) == "changed"
    monkeypatch.setattr(fleet.s, "gateway_rekey_active", lambda slot: True)
    with pytest.raises(ApiError) as e:
        part.fleet_start("v3.5.0")
    assert _why(e) == "links"
    monkeypatch.setattr(fleet.s, "gateway_rekey_active", lambda slot: False)
    assert part.fleet_start("v3.5.0") is None and part.fleet_running() is True
    with pytest.raises(ApiError) as e:
        part.fleet_start("v3.5.0")
    assert _why(e) == "running"


def test_a_reserve_refusal_is_a_code_and_stays_words_on_the_prior_path(fleet, monkeypatch):
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))

    def away():
        raise ServiceError("away")
    monkeypatch.setattr(fleet.s, "reserve_refuse_if_away", away)
    monkeypatch.setattr(fleet.s, "reserve_paired", lambda: True)
    monkeypatch.setattr(fleet.s, "reserve_away", lambda: True)
    monkeypatch.setattr(fleet.s, "reserve_peer_name", lambda: "Beta")
    with pytest.raises(ServiceError, match="away"):
        fleet.s.fleet_start("v3.5.0")
    with pytest.raises(ApiError) as e:
        _part(fleet).fleet_start("v3.5.0")
    assert e.value.data == {"why": "reserve_away", "peer": "Beta"}
    assert fleet.run() == {}, "отказ резерва оставил ход"


def test_the_tick_answers_with_commands_of_the_contract(fleet):
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1)
    assert fleet.start() == ""
    out = _part(fleet).fleet_tick()
    assert isinstance(out, FleetOut) and out.server == "apply" and out.step is not None
    assert out.step.tag == "v3.5.0" and out.step.sha256 == rel("v3.5.0", both=True).sha256 and out.step.generation == 1
    fleet.s.fleet_server_act(fleet_order.FleetOut(server="apply", step=fleet.s.agent.fleet.release_of("v3.5.0")))
    fleet.server("3.5.0")
    out = _part(fleet).fleet_tick()
    st = fleet.st(1)
    assert out.send == [Send(slot=1, what="upd", body=UpdBody(id=st["id"], target="v3.5.0", digest=st["digest"],
                                                              why="fleet", hold=True, tries=0))]
    assert out.facts == [] and out.live is True


def test_catch_up_answers_with_facts_and_reason_codes(fleet):
    _behind(fleet)
    out = _part(fleet).fleet_hello(1)
    st = fleet.st(1)
    assert [(s.slot, s.what, s.body.why, s.body.hold) for s in out.send] == [(1, "upd", "catchup", False)]
    out = _part(fleet).fleet_ack(1, Ack(id=st["id"], state="failed", step="", error="E-NET  down"))
    assert out.facts == [FleetFact(kind="gw_catchup_failed", slot=1, version="v3.4.1",
                                   reason=Reason(why="gateway", detail="E-NET down"), tries=1)]
    assert fleet.st(1)["next_at"], "повтор не назначен"


def test_a_silent_gateway_is_the_no_answer_code_and_its_words_are_stored(fleet, monkeypatch):
    _behind(fleet)
    _part(fleet).fleet_hello(1)
    later = timeutil.now() + datetime.timedelta(seconds=_common.GW_STEP_MAX_S + 5)
    monkeypatch.setattr(timeutil, "now", lambda: later)
    out = _part(fleet).fleet_tick()
    assert [(f.kind, f.reason) for f in out.facts] == [("gw_catchup_failed", Reason(why="gw_no_answer"))]
    assert fleet.st(1)["error"] == {"why": "gw_no_answer"}, "в состоянии шлюза — другой код причины"
    assert Words().stored(fleet.st(1)["error"]) == notes_.GW_NO_ANSWER, "на экране — другие слова причины"


def test_the_event_is_built_from_the_fact_with_the_same_text_and_marks(fleet):
    """Событие из факта: администратору, без звука, с «🔁 Повторить» слота; текст шаблона по
    полям события — тот же, что у прежней функции текста."""
    from datetime import timezone

    from awgbot.bot import notifier
    from awgbot.bot.events import href, markup
    from awgbot.render import events as render
    _behind(fleet)
    fleet.hello(1, "3.4.0")
    eventkit.take(fleet.s)
    out = fleet.ack(1, "failed", error="E-NET")
    assert out.facts == [] and out.notes == []
    [note] = eventkit.take(fleet.s)
    gw = fleet.s.db.gateway(1)
    bot = getattr(fleet.s, "bot_username", "") or ""
    want = notes_.gw_catchup_failed(fleet.s._gw_name(gw), gw.label or "", "v3.4.1", "E-NET", 1, slot=1,
                                    bot_username=bot)
    shown = render.resolve_refs(render.find(note.kind, note.variant, "admin").marked(note.fields, timezone.utc),
                                href.of(fleet.s))
    assert (note.role, note.urgency, shown) == ("admin", "silent", want)
    assert markup.of(note.actions, note.fields) == notifier.action_markup(("gw_retry", 1))
    assert (note.kind, note.variant) == (ev.evt_gateway_catchup_failed, "retry")


def test_a_caught_up_gateway_is_a_fact_and_an_event(fleet):
    _behind(fleet)
    fleet.hello(1, "3.4.0")
    fleet.ack(1, "accepted")
    fleet.online(1, "3.4.1")
    eventkit.take(fleet.s)
    st = fleet.st(1)
    out = fleet.s.agent.fleet.ack(1, {"id": st["id"], "state": "done", "step": "v3.4.1", "error": ""})
    assert [(f.kind, f.slot, f.version) for f in out.facts] == [("gw_caught_up", 1, "v3.4.1")]
    from awgbot.domain.fleet.notes import told
    told(fleet.s, out)
    assert out.facts == [] and out.notes == []
    assert eventkit.said(fleet.s) == [(ev.evt_gateway_caught_up, "", "admin", 0)]


def test_a_fact_about_a_removed_slot_says_nothing(fleet):
    """Строки слота нет (снят, пока шла команда) — нет и события, факт из итога уходит."""
    from awgbot.domain.fleet.notes import told
    out = _common.Out()
    out.facts.append(FleetFact(kind="gw_caught_up", slot=9, version="v3.4.1"))
    told(fleet.s, out)
    assert out.facts == [] and eventkit.queued(fleet.s) == []


def test_plan_card_progress_delivered_message_and_slot_drop(fleet):
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1)
    fleet.slot(2)
    fleet.active(1)
    part = _part(fleet)
    plan = part.fleet_plan("v3.5.0")
    assert isinstance(plan, FleetPlan) and plan.tag == "v3.5.0" and plan.server == "v3.4.0"
    assert [g.slot for g in plan.gateways] == [1, 2] and plan.run is None and plan.wait is None
    assert part.fleet_card(7) is None and isinstance(part.fleet_card(1), FleetCard)
    assert part.fleet_progress() is None and part.fleet_gw_target() == "v3.4.0"
    assert fleet.start() == ""
    assert part.fleet_progress() == RunProgress(tag="v3.5.0", n=1, total=3)
    part.fleet_message_put(55, 77)
    assert fleet.run()["msg"] == [55, 77]
    assert part.fleet_plan("v3.5.0").run.message.message == 77
    fleet.s.agent.fleet.slot_set(2, {"id": "abcd0001", "pending": "upd_commit", "hold": True})
    part.fleet_delivered(2, "upd_commit", UpdBody(id="abcd0001"))
    assert (fleet.st(2)["pending"], fleet.st(2)["hold"]) == ("", False)
    part.slot_drop(2)
    assert fleet.st(2) == {} and fleet.s.db.get_state(fleet_state.slot_key(2)) == ""


def test_a_retry_without_a_run_to_repeat_does_nothing_and_a_gateway_retry_is_a_code(fleet):
    part = _part(fleet)
    assert part.fleet_retry() is None
    with pytest.raises(ApiError) as e:
        part.fleet_gw_retry(1)
    assert _why(e) == "nothing"


# ── слова причин ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("reason", [
    Reason(why="gw_no_answer"), Reason(why="gw_revert_no_answer"), Reason(why="server_step_late"),
    Reason(why="server_step_not_applied"), Reason(why="needs_gw"), Reason(why="server_not_back"),
    Reason(why="server_no_prev"), Reason(why="server_silent", minutes=7),
    Reason(why="server_held_away", peer="Beta"), Reason(why="server_held_guest", peer="Beta"),
])
def test_a_reason_code_survives_its_stored_words(reason):
    words = Words()
    assert words.reason_of(words.reason(reason), reason.why.startswith("server")) == reason


def test_free_words_are_the_gateway_or_the_server_step_by_who_failed():
    words = Words()
    assert words.reason_of("E-NET", False) == Reason(why="gateway", detail="E-NET")
    assert words.reason_of("E-NET", True) == Reason(why="server_apply_failed", detail="E-NET")
    assert words.reason_of("", True) is None
