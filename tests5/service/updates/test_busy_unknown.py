"""Занятость и «не узнать» в обновлениях: состояние модуля без службы хоста, одно чтение поколения на план, отказ
службы хоста при идущем переезде, `busy{why}` до сети и до первой записи, повтор нажатия тем же ключом, отказ чтения
поколения в ступени сервера; поколение — одно чтение на действие и только до первой записи, ход набора и его счёт —
без него.

Цена ошибки: при идущем переезде и молчащей службе хоста главная администратора не открывается (строка
«⬆️ Доступна» пропадает вместе с ней); отказ «идёт установка» хранится под ключом идемпотентности до суток, и то же
нажатие после конца установки получает старый отказ вместо хода; отказ «занято» успевает сбросить догоны или
сходить на GitHub; обновление встаёт мимо потолка поколения, когда поколение не прочиталось; отказ чтения поколения
перед ступенью сервера судится как неузнанный исход установки, и набор откатывается с ложной причиной «не
применилось»; при идущем ходе набора главная падает от молчания службы хоста; повтор откатившегося хода теряет
его, если поколение ответило не на оба чтения; ход записан без слова старта; два нажатия пишут два хода; ступень,
перед которой поколение не отвечает каждый такт, ждёт без срока.
"""
from __future__ import annotations

import pytest

from awgbot.common import net4

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.migration.model import Generation, MigrationState
from awgbot.agent.serve import ACTORS, CLASSES
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import BUSY_WAIT_S
from awgbot.agent.updates.store import RUN, Store
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError, HostRefusal
from awgbot.proto.idem import MemoryIdem
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.types import IfName
from tests5.kit import refused

from ._make import NEWER, VERSION, Gw, accept_apply, bare, host_state

SILENT = HostRefusal(op="awg.gen", code="timeout")


def _migration(u, *, silent: bool = False) -> None:
    """Идёт переезд к поколению 2; `silent` — служба хоста не отвечает на чтение поколения."""
    u.p.migration.reset("state").answer("state", MigrationState(stage="running", window=IfName("awg1")))
    u.p.migration.reset("generation")
    if silent:
        u.p.migration.answer_with("generation", _raise)
    else:
        u.p.migration.answer("generation", Generation(applied=1, target=3, pending=True, aim=2))


def _raise() -> Generation:
    raise HostRefused(SILENT)


def _flaky(u, answers: int) -> None:
    """Идёт переезд; служба хоста отвечает на первые `answers` чтений поколения, дальше молчит."""
    left = [answers]

    def gen() -> Generation:
        if left[0] <= 0:
            raise HostRefused(SILENT)
        left[0] -= 1
        return Generation(applied=1, target=3, pending=True, aim=2)
    _migration(u)
    u.p.migration.reset("generation").answer_with("generation", gen)


def _started(u) -> list[str]:
    return [e.fields["run"] for e in u.st.events.of("evt_softwareUpdate_fleet_progress") if e.variant == "started"]


def _listed(u):
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER, gen=3)
    u.st.tick("updates.check")
    assert bare(u.api.state().available) == NEWER


def _gens(u) -> int:
    return len(u.p.migration.calls_of("generation"))


# ── состояние — знание модуля ────────────────────────────────────────────────

def test_the_state_never_reads_the_generation_and_answers_while_the_host_is_silent(u):
    _listed(u)
    _migration(u, silent=True)
    st = u.api.state()
    assert bare(st.available) == NEWER, "найденная версия пропала с главной"
    assert _gens(u) == 0, "состояние модуля ходило за поколением ядра"


def test_the_plan_reads_the_generation_once(u):
    _listed(u)
    _migration(u)
    plan = u.api.plan()
    assert plan.blocked is not None and plan.blocked.generation == 2
    assert _gens(u) == 1, "план читал поколение не один раз"


@pytest.mark.parametrize("op, args", [("plan", ()), ("pick", ()), ("gate", ("v" + NEWER,)), ("check", ())])
def test_a_silent_host_during_the_migration_is_unavailable_and_erases_nothing(u, op, args):
    _listed(u)
    listed = [r.tag for r in u.api.releases()]
    _migration(u, silent=True)
    e = refused(getattr(u.api, op), *args)
    assert (e.name, e.data["via"]) == ("unavailable", "core")
    assert bare(u.api.state().available) == NEWER and [r.tag for r in u.api.releases()] == listed, \
        "отказ службы хоста стёр найденную цель или список"


def test_a_silent_host_refuses_the_start_without_a_run(make):
    u = make(Gw(1))
    _listed(u)
    _migration(u, silent=True)
    e = refused(u.api.fleet_start, "v" + NEWER)
    assert (e.name, e.data["via"]) == ("unavailable", "core")
    assert u.api.run() is None and u.p.fleet.said == []


def test_apply_with_a_silent_host_refuses_instead_of_going_past_the_ceiling(u):
    _listed(u)
    [ref] = [r for r in u.api.releases() if bare(r.tag) == NEWER]
    _migration(u, silent=True)
    accept_apply(u.p)
    e = refused(u.api.apply, ref)
    assert (e.name, e.data["via"]) == ("unavailable", "core")
    assert "update.apply" not in u.p.host.ops(), "поколение не узнано — а выпуск отдан установщику"


# ── занятость: тот же ключ после её конца ────────────────────────────────────

def _disp(u) -> InProc:
    disp = Dispatcher(classes=CLASSES, primary=frozenset({"bot"}), actor_rules=ACTORS, idem=MemoryIdem())
    disp.add("updates", updates_api.Api, u.api, only=frozenset({"fleet_start"}))
    return InProc(disp, client="bot", part="bot", via="agent")


def _press(wire: InProc, key: str):
    got, _fds = wire.call("updates.fleet_start", {"tag": "v" + NEWER}, actor="telegram:1", idem=key)
    return got


def _busy_then_free(u, why: str):
    """Занятость `why` и её конец."""
    if why == "installing":
        host_state(u.p, busy=True)
        return lambda: host_state(u.p)
    if why == "links":
        u.p.fleet.rekeying.add(1)
        return u.p.fleet.rekeying.clear
    if why == "check":
        u.p.gh.down = True
        return lambda: setattr(u.p.gh, "down", False)
    store = Store(u.st.kernel)
    store.put_dict(RUN, {"id": "r0", "tag": "v" + NEWER, "prev": "v" + VERSION, "state": "running", "steps": [],
                         "undo": 0, "revert_failed": []})
    return lambda: store.put_dict(RUN, {**store.get_dict(RUN), "state": "rolled_back"})


@pytest.mark.parametrize("why, name", [("installing", "busy"), ("links", "busy"), ("running", "busy"),
                                       ("check", "unavailable")])
def test_the_same_press_after_the_busy_end_starts_the_run(make, why, name):
    u = make(Gw(1))
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    wire = _disp(u)
    free = _busy_then_free(u, why)
    with pytest.raises(ApiError) as e:
        _press(wire, "bot-DUMMY.1")
    assert (e.value.name, e.value.data) == (name, {"why": why}), "занятость — не тем классом или с лишними данными"
    free()
    got = _press(wire, "bot-DUMMY.1")
    assert got and got != "r0" and u.api.run().id == got, "тот же ключ после конца занятости получил старый отказ"


# ── занятость ничего не трогает ──────────────────────────────────────────────

def test_a_press_during_a_run_does_not_go_to_github(make):
    u = make(Gw(1))
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    first = u.api.fleet_start("v" + NEWER)
    asked, before = len(u.p.gh.asked), u.api.run()
    e = refused(u.api.fleet_start, "v" + NEWER)
    assert (e.name, e.data) == ("busy", {"why": "running"})
    assert len(u.p.gh.asked) == asked, "второе нажатие ходило на GitHub"
    assert u.api.run() == before and before.id == first


@pytest.mark.parametrize("why", ["installing", "links", "running"])
def test_a_busy_press_goes_neither_to_github_nor_to_the_check_note(make, why):
    u = make(Gw(1))
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    _busy_then_free(u, why)
    asked, before, checked = len(u.p.gh.asked), u.api.run(), u.api.state().checked
    e = refused(u.api.fleet_start, "v" + NEWER)
    assert (e.name, e.data) == ("busy", {"why": why})
    assert len(u.p.gh.asked) == asked, "нажатие при занятости ходило на GitHub"
    assert u.api.run() == before and u.api.state().checked == checked, "отказ «занято» что-то записал"


def _while_listing(monkeypatch, act) -> None:
    """`act` — один раз, пока нажатие ходит за списком выпусков (после проверок до сети, до замка)."""
    real, done = net4.urlopen, []

    def hooked(req, *a, **kw):
        if not done:
            done.append(1)
            act()
        return real(req, *a, **kw)
    monkeypatch.setattr(net4, "urlopen", hooked)


def test_a_run_begun_while_the_press_was_listing_is_busy_and_stays_the_only_one(make, monkeypatch):
    u = make(Gw(1))
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    first: list[str] = []
    _while_listing(monkeypatch, lambda: first.append(u.api.fleet_start("v" + NEWER)))
    e = refused(u.api.fleet_start, "v" + NEWER)
    assert (e.name, e.data) == ("busy", {"why": "running"}), "второе нажатие начало свой ход"
    assert first and u.api.run().id == first[0] and _started(u) == first


def test_a_rekey_begun_while_the_press_was_listing_is_busy_without_a_run(make, monkeypatch):
    u = make(Gw(1))
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    _while_listing(monkeypatch, lambda: u.p.fleet.rekeying.add(1))
    e = refused(u.api.fleet_start, "v" + NEWER)
    assert (e.name, e.data) == ("busy", {"why": "links"})
    assert u.api.run() is None and _started(u) == []


def _rolled_back_with_a_spent_catchup(make):
    u = make(Gw(1))
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    u.api.check()
    store = Store(u.st.kernel)
    store.put_dict(RUN, {"id": "r1", "tag": "v" + NEWER, "prev": "v" + VERSION, "state": "rolled_back", "steps": [],
                         "undo": 0, "revert_failed": [], "failed_on": 1, "reason": ""})
    store.gw_put(1, {"id": "c1", "run": "", "why": "catchup", "target": "v" + NEWER, "prev": "v" + VERSION,
                     "state": "failed", "tries": 3, "final": True, "next_at": ""})
    return u


def test_a_retry_during_a_rekey_leaves_the_run_and_the_catchups_as_they_were(make):
    u = _rolled_back_with_a_spent_catchup(make)
    u.p.fleet.rekeying.add(1)
    run, gw = u.api.run(), u.api.gateway(1)
    e = refused(u.api.fleet_retry)
    assert (e.name, e.data) == ("busy", {"why": "links"})
    assert u.api.run() == run
    assert u.api.gateway(1) == gw, "отказ «занято» сбросил исчерпанные догоны"


def test_a_retry_without_a_run_during_a_rekey_resets_the_catchups(make):
    """Без откатившегося хода «повторить» смену ключей не проверяет: исчерпанные догоны сбрасываются."""
    u = _rolled_back_with_a_spent_catchup(make)
    store = Store(u.st.kernel)
    store.put_dict(RUN, {**store.get_dict(RUN), "state": "done"})
    u.p.fleet.rekeying.add(1)
    assert u.api.fleet_retry() is None
    step = u.api.gateway(1).step
    assert step is not None and (step.tries, step.final) == (0, False), "смена ключей помешала сбросу догонов"


def test_a_gateway_retry_during_a_run_is_busy(make):
    u = _rolled_back_with_a_spent_catchup(make)
    store = Store(u.st.kernel)
    store.put_dict(RUN, {**store.get_dict(RUN), "state": "running"})
    gw = u.api.gateway(1)
    e = refused(u.api.fleet_gw_retry, 1)
    assert (e.name, e.data) == ("busy", {"why": "running"})
    assert u.api.gateway(1) == gw


# ── ступень сервера: поколение не прочиталось ────────────────────────────────

def _refuse_inside_apply() -> Generation:
    """Поколение отвечает такту и не отвечает ступени — окно между двумя чтениями одного такта."""
    import sys
    f = sys._getframe(1)
    while f is not None:
        if f.f_code.co_name == "apply" and f.f_globals.get("__name__") == "awgbot.agent.updates._self.apply":
            raise HostRefused(SILENT)
        f = f.f_back
    return Generation(applied=1, target=3, pending=True, aim=2)


def test_a_refused_generation_read_at_the_server_step_is_not_started_and_not_rolled_back(make):
    u = make()
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    u.api.fleet_start("v" + NEWER)
    _migration(u)
    u.p.migration.reset("generation").answer_with("generation", _refuse_inside_apply)
    u.st.tick("updates.fleet")
    run = u.api.run()
    assert run.state == "running" and run.reason is None, "отказ чтения до установки откатил набор"
    assert run.server_step is None, "ступень, которая не начиналась, отмечена как идущая"
    assert "update.apply" not in u.p.host.ops()
    u.st.clock.shift(seconds=120)                        # окно запуска установщика прошло бы — отката нет
    _migration(u)
    got = accept_apply(u.p)
    u.st.tick("updates.fleet")
    assert len(got) == 1 and u.api.run().server_step == "apply", "следующий такт не поставил ступень"
    assert u.api.run().reason is None


def _refuse_each_step(u, refusal: str) -> None:
    """Такт видит службу хоста свободной, а ступень не начинается: поколение не читается внутри `apply` либо сам
    `update.apply` отвечает «не начато, временно» (`busy` — занято, `absent` — службы хоста нет на связи)."""
    if refusal == "generation":
        _migration(u)
        u.p.migration.reset("generation").answer_with("generation", _refuse_inside_apply)
    elif refusal == "busy":
        u.p.host.reset("update.apply").refuse("update.apply", "busy", why="job")
    else:
        u.p.host.reset("update.apply").refuse("update.apply", "unavailable", why="absent")


@pytest.mark.parametrize("refusal, code", [("generation", "host"), ("busy", "busy"), ("absent", "host")])
def test_a_step_refused_not_started_at_every_tick_rolls_back_after_the_busy_wait(make, refusal, code):
    u = make()
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    u.api.fleet_start("v" + NEWER)
    _refuse_each_step(u, refusal)
    u.st.tick("updates.fleet")
    u.st.clock.shift(seconds=BUSY_WAIT_S - 60)
    _refuse_each_step(u, refusal)
    u.st.tick("updates.fleet")
    assert u.api.run().state == "running" and u.api.run().reason is None, "откат раньше срока ожидания"
    u.st.clock.shift(seconds=120)
    _refuse_each_step(u, refusal)
    u.st.tick("updates.fleet")
    run = u.api.run()
    assert run.state in ("rolling_back", "rolled_back"), "ступень, которая каждый такт не начинается, ждёт без срока"
    assert run.reason is not None and (run.reason.why, run.reason.code) == ("server_apply_failed", code), \
        "причина отката — не по отказу"
    if refusal == "generation":
        assert "update.apply" not in u.p.host.ops()


# ── поколение: одно чтение на действие, до первой записи; ход и его счёт — без него ──

def test_the_run_and_the_state_answer_during_a_run_while_the_host_is_silent(make):
    u = make(Gw(1))
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    u.api.fleet_start("v" + NEWER)
    _migration(u, silent=True)
    run = u.api.run()
    assert run.state == "running" and (run.n, run.total) == (1, 2), "шаг хода посчитан не по записи хода"
    assert bare(u.api.state().available) == NEWER
    assert _gens(u) == 0, "ход набора читал поколение для главной"


def test_the_start_reads_the_generation_once_before_the_run_is_written_and_tells_started(make):
    u = make(Gw(1))
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    _flaky(u, 1)
    rid = u.api.fleet_start("v" + NEWER)
    assert _gens(u) == 1, "старт читал поколение не один раз"
    assert u.api.run().id == rid and _started(u) == [rid], "ход записан без слова старта"


def test_a_silent_host_at_the_retry_keeps_the_rolled_back_run_and_the_catchups(make):
    u = _rolled_back_with_a_spent_catchup(make)
    run, gw = u.api.run(), u.api.gateway(1)
    _migration(u, silent=True)
    e = refused(u.api.fleet_retry)
    assert (e.name, e.data["via"]) == ("unavailable", "core")
    assert u.api.run() == run, "отказ чтения поколения закрыл откатившийся ход"
    assert u.api.gateway(1) == gw, "отказ чтения поколения сбросил догоны"
    _migration(u)
    rid = u.api.fleet_retry()
    assert rid and u.api.run().id == rid and u.api.run().state == "running", "повторить после отказа нечего"


def test_the_retry_reads_the_generation_once_and_tells_started(make):
    u = _rolled_back_with_a_spent_catchup(make)
    _flaky(u, 1)
    rid = u.api.fleet_retry()
    assert _gens(u) == 1, "повтор читал поколение не один раз"
    assert u.api.run().id == rid and _started(u) == [rid]


def test_the_gate_of_the_server_names_the_ceiling_of_the_migration(u):
    _listed(u)
    _migration(u)
    g = u.api.gate("v" + NEWER)
    assert g is not None and (g.why, g.need) == ("generation", "2")
    assert _gens(u) == 1


def test_the_plan_without_releases_does_not_ask_the_host(u):
    _migration(u, silent=True)
    plan = u.api.plan()
    assert plan.tag == "" and plan.blocked is None
    assert _gens(u) == 0, "план без списка выпусков ходил за поколением"


def test_a_slot_read_refused_at_the_start_leaves_no_run_without_started(make):
    u = make(Gw(1))
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    u.p.fleet.slots.reset("channel").answer_with("channel", lambda slot: _raise())
    e = refused(u.api.fleet_start, "v" + NEWER)
    assert (e.name, e.data["via"]) == ("unavailable", "core")
    assert u.api.run() is None and _started(u) == [], "ход записан, а слова старта нет"
