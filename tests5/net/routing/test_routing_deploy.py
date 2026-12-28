"""Развёртывание обвязки — долгая операция: действие принимает и сразу отвечает состоянием, исход доводит такт
`routing.provision` ровно одним событием; потерянный итог судит факт ресурса, а не отказ чтения итога.

Цена ошибки: кнопка «Развернуть» висит до 40 минут и через две минуты говорит «не ответил», хотя работа идёт;
второе нажатие ставит второе задание; перезапуск агента посреди развёртывания теряет исход навсегда; перезапуск
службы хоста превращает развёрнутую обвязку в «отказ»; исход звучит дважды или ни разу; ответ «не узнать»
выключает доступ всем, хотя обвязка цела; переключение при занятом замке хранится под ключом как отказ.
"""
from __future__ import annotations

import json
import threading
from typing import get_args

import pytest

from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing import sync as sync_mod
from awgbot.agent.routing.access.subject import layer
from awgbot.agent.routing.live import active as active_mod
from awgbot.agent.routing.model import DeployStep
from awgbot.agent.kernel.sched import OnStart
from awgbot.agent.serve import ACTORS, CLASSES
from awgbot.core.job.model import Started
from awgbot.core.route.model import ProvStep
from awgbot.proto.codec import MethodCodec
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.idem import MemoryIdem
from awgbot.proto.transport.inproc import InProc

from awgbot.agent.kernel.errors import WriteBusy
from awgbot.core.model import Ran
from awgbot.core.route.model import Provisioned
from awgbot.proto.types import OS_TEXT_MAX

from ._make import ON, JOB, slot, two, seen

EVT = "evt_regionalRouting_provision"
TICK = "routing.provision"
KEY = "routing_deploy"


def _accept(w):
    with w.as_(1):
        return w.rt.provision()


def _engine(w):
    with w.as_(1):
        return w.rt.engine()


def _variants(w) -> list[str]:
    return [e.variant for e in seen(w, EVT)]


def _layer_off(w) -> None:
    """Обвязка по факту не стоит: резолвера нет."""
    facts = w.route._facts

    def no_dnsmasq(link, subnets):
        got = facts(link, subnets)
        return type(got)(**{**got.__dict__, "dnsmasq": False})
    w.route.host.reset("route.facts").answer_with("route.facts", w.route._logged("route.facts", no_dnsmasq))


def test_the_step_words_are_those_of_the_host():
    assert get_args(DeployStep) == get_args(ProvStep)


def test_provision_answers_running_before_the_job_ends(make):
    w = make(base_link=None)
    got = _accept(w)
    assert got.deploy is not None and got.deploy.state == "running"
    assert got.why == "provisioning"
    assert "route.provision_result" not in w.route.ops() and "job.wait" not in w.route.ops()
    assert ("wake", TICK, 0, 0) in w.layers["routing"].sched.requests
    assert seen(w, EVT) == []


def test_a_second_provision_while_running_is_busy_and_starts_nothing(make):
    w = make(base_link=None)
    _accept(w)
    with w.as_(1), pytest.raises(ApiError) as e:
        w.rt.provision()
    assert (e.value.name, e.value.data) == ("busy", {"why": "job", "kind": "routeprov"})
    assert w.route.ops("route.provision") == ["route.provision"]


def test_the_tick_after_success_writes_the_link_settles_and_says_once(make):
    w = make(settings=dict(ON), slots=[slot(1)])
    w.route.alive = {1}
    _accept(w)
    n0 = len(w.route.journal)
    w.tick(TICK)
    assert w.slots.calls_of("base_link_put") == [{"link": "awglink"}]
    assert w.rt._core.store.get(KEY) == ""
    assert _variants(w) == ["done"]
    assert "route.rules_put" in [op for op, _ in w.route.journal[n0:]], "сверка после удачи не шла"
    n1 = len(w.route.journal)
    w.tick(TICK)
    assert _variants(w) == ["done"] and w.route.journal[n1:] == []
    assert _engine(w).deploy is None


def test_a_refused_step_stays_failed_until_the_next_provision(make):
    w = make(base_link=None)
    w.route.provision_end = ("refused", "pkg_install", "apt")
    _accept(w)
    w.tick(TICK)
    got = _engine(w)
    assert got.deploy is not None and (got.deploy.state, got.deploy.why, got.deploy.step) == ("failed", "script", "apt")
    assert got.provisioned is False and w.rt._core.mem.provisioned is False
    (e,) = seen(w, EVT)
    assert e.variant == "failed" and e.fields["reason"] == "script" and e.fields["step"] == "apt"
    assert e.fields["cause"] == "pkg_install"
    w.route.provision_end = ("ok", None, None)
    again = _accept(w)
    assert again.deploy is not None and again.deploy.state == "running"


def test_an_unwritten_link_is_failed_base_link(make):
    w = make(base_link=None)
    w.slots.reset("base_link_put").refuse("base_link_put", "failed", {"why": "conf", "os": "DUMMY"})
    _accept(w)
    w.tick(TICK)
    d = _engine(w).deploy
    assert d is not None and (d.state, d.why) == ("failed", "base_link")
    assert w.rt._core.mem.provisioned is False
    assert _variants(w) == ["failed"]


def _lost(w) -> None:
    w.route.refuse("job.wait", "invalid", "unknown")


def test_a_lost_result_while_the_kind_still_runs_waits(make):
    w = make(base_link=None)
    _accept(w)
    _lost(w)
    w.route.running = ["routeprov"]
    at = w.tick(TICK)
    assert at is not None, "следующий взгляд на факт не назначен"
    assert seen(w, EVT) == [] and json.loads(w.rt._core.store.get(KEY))["state"] == "running"


def test_a_lost_result_with_the_layer_standing_is_done(make):
    w = make(base_link=None)
    _accept(w)
    _lost(w)
    w.tick(TICK)
    assert _variants(w) == ["done"] and w.rt._core.store.get(KEY) == ""


def test_a_lost_result_with_the_layer_down_is_interrupted_with_the_layer(make):
    w = make(base_link=None)
    _accept(w)
    _lost(w)
    _layer_off(w)
    w.tick(TICK)
    (e,) = seen(w, EVT)
    assert (e.variant, e.fields["reason"], e.fields["cause"]) == ("failed", "interrupted", "no_dnsmasq")
    d = _engine(w).deploy
    assert d is not None and (d.why, d.layer) == ("interrupted", "no_dnsmasq")


def test_a_lost_result_with_unread_facts_decides_nothing(make):
    w = make(base_link=None)
    _accept(w)
    _lost(w)
    w.route.refuse("route.facts", "unavailable", "io")
    assert w.tick(TICK) is not None, "следующий взгляд на факт не назначен"
    assert seen(w, EVT) == [] and json.loads(w.rt._core.store.get(KEY))["state"] == "running"


def test_a_record_left_by_a_restart_is_finished_at_the_start(make):
    w = make(base_link=None)
    _accept(w)
    w.restart()
    assert isinstance(w.job(TICK).when, OnStart)
    w.tick(TICK)
    assert _variants(w) == ["done"]


@pytest.mark.parametrize("code, why", [("unavailable", "scripts"), ("busy", "update")])
def test_a_refused_entry_leaves_no_record_and_no_event(make, code, why):
    w = make(base_link=None)
    w.route.refuse("route.provision", code, why)
    with w.as_(1), pytest.raises(Exception):
        w.rt.provision()
    assert w.rt._core.store.get(KEY) == ""
    w.tick(TICK)
    assert seen(w, EVT) == []


def test_an_unknown_start_keeps_the_record_and_the_repeat_is_busy(make):
    w = make(base_link=None)
    w.route.refuse("route.provision", "timeout", "io")
    with w.as_(1), pytest.raises(Exception):
        w.rt.provision()
    assert json.loads(w.rt._core.store.get(KEY))["state"] == "running"
    w.route.allow("route.provision")
    with w.as_(1), pytest.raises(ApiError) as e:
        w.rt.provision()
    assert e.value.name == "busy"


@pytest.mark.parametrize("outcome", ["done", "script", "base_link", "lost_up", "lost_down", "restart"])
def test_every_accepted_provision_ends_in_exactly_one_event(make, outcome):
    w = make(base_link=None)
    if outcome == "script":
        w.route.provision_end = ("refused", "exit", "host")
    if outcome == "base_link":
        w.slots.reset("base_link_put").refuse("base_link_put", "failed", {"why": "conf"})
    _accept(w)
    if outcome.startswith("lost"):
        _lost(w)
    if outcome == "lost_down":
        _layer_off(w)
    if outcome == "restart":
        w.restart()
    for _ in range(3):
        w.tick(TICK)
    assert len(seen(w, EVT)) == 1


def test_an_unknown_selfcheck_keeps_the_working_verdict_and_rechecks(make):
    w = make(settings=dict(ON), slots=[slot(1)])
    w.route.alive = {1}
    w.run_start()
    assert _engine(w).working is True
    from awgbot.agent.routing import engine as engine_mod
    engine_mod.invalidate(w.rt._core)
    w.route.refuse("route.facts", "unavailable", "io")
    assert _engine(w).working is True, "«не узнать» затёрло «работает»"
    n0 = len(w.route.ops("route.facts"))
    _engine(w)
    assert len(w.route.ops("route.facts")) > n0, "следующий вызов не перепроверил"


def test_subject_reads_no_host_without_memory_and_the_start_fills_it(make):
    w = make(settings=dict(ON), slots=[slot(1)])
    w.route.alive = {1}
    assert layer(w.rt._core) == "off"
    assert w.route.ops("route.facts") == []
    w.run_start()
    assert w.rt._core.mem.selfcheck is not None
    assert layer(w.rt._core) == "ok"


def test_the_sync_reads_the_roster_under_the_rebuild_lock(make, monkeypatch):
    w = two(make)
    held: list[bool] = []
    load = sync_mod.load

    def seen_load(c):
        held.append(c.mutation._is_owned())
        return load(c)
    monkeypatch.setattr(sync_mod, "load", seen_load)
    sync_mod.reconcile(w.rt._core)
    assert held and all(held), held


def test_a_switch_under_a_held_lock_is_busy_switching_and_a_repeat_runs(make, monkeypatch):
    w = two(make)
    monkeypatch.setattr(active_mod, "SWITCH_WAIT_S", 0.01)
    took, done = threading.Event(), threading.Event()

    def hold():
        with w.rt._core.switch:
            took.set()
            done.wait(5)
    t = threading.Thread(target=hold)
    t.start()
    took.wait(5)
    try:
        with w.as_(1), pytest.raises(ApiError) as e:
            w.rt.switch(2)
    finally:
        done.set()
        t.join(5)
    assert (e.value.name, e.value.data) == ("busy", {"why": "switching"})
    with w.as_(1):
        w.rt.switch(2)
    assert w.rt.active().slot == 2


def test_a_busy_switch_on_the_wire_runs_on_the_repeat_under_the_same_key(make, monkeypatch):
    """`busy` под ключом действия не хранится: повтор тем же ключом исполняется, а не получает прежний отказ."""
    w = two(make)
    monkeypatch.setattr(active_mod, "SWITCH_WAIT_S", 0.01)
    disp = Dispatcher(classes=CLASSES, primary=frozenset({"bot"}), actor_rules=ACTORS, idem=MemoryIdem())
    disp.add("routing", routing_api.Api, w.rt, only=frozenset({"switch"}))
    bot = InProc(disp, client="bot", part="bot", via="agent")
    took, done = threading.Event(), threading.Event()

    def hold():
        with w.rt._core.switch:
            took.set()
            done.wait(5)
    t = threading.Thread(target=hold)
    t.start()
    took.wait(5)
    try:
        with w.as_(1), pytest.raises(RemoteError) as e:
            bot.call("routing.switch", {"slot": 2}, actor="telegram:1", idem="1:1")
    finally:
        done.set()
        t.join(5)
    assert (e.value.name, e.value.data.get("why")) == ("busy", "switching")
    with w.as_(1):
        bot.call("routing.switch", {"slot": 2}, actor="telegram:1", idem="1:1")
    assert w.rt.active().slot == 2


def test_a_busy_provision_touches_nothing_on_the_host(make):
    """Ответ `busy` дан по записи до любого хода к службе хоста: значения хоста не переписываются вторым нажатием."""
    w = make(base_link=None)
    _accept(w)
    n0 = len(w.route.journal)
    with w.as_(1), pytest.raises(ApiError):
        w.rt.provision()
    assert w.route.journal[n0:] == []


def test_the_record_stands_before_the_job_starts(make):
    """Запись намерения — до запуска задания: перезапуск агента между ними оставил бы задание без владельца."""
    w = make(base_link=None)
    at_start: list[str] = []

    def start(keepalive):
        at_start.append(w.rt._core.store.get(KEY))
        return Started(job=JOB)
    w.route.host.reset("route.provision").answer_with("route.provision", w.route._logged("route.provision", start))
    _accept(w)
    assert at_start and json.loads(at_start[0])["state"] == "running"


def test_a_failure_with_words_out_of_form_still_sounds_with_its_reason(make):
    """Шаг и причина не по форме кода в событие не идут, но исход звучит — причиной `reason`."""
    w = make(base_link=None)
    w.route.provision_end = ("refused", "Not-A-Code", "Apt Step")
    _accept(w)
    w.tick(TICK)
    (e,) = seen(w, EVT)
    assert e.variant == "failed" and e.fields["reason"] == "script"
    assert "step" not in e.fields and "cause" not in e.fields
    d = _engine(w).deploy
    assert d is not None and (d.state, d.why) == ("failed", "script")


@pytest.mark.parametrize("op, args", [
    ("grants_put", {"profiles": list(range(1, 1002)), "allowed": True}),
    ("subject_put", {"profile": 1, "changes": [{"device": i, "on": True} for i in range(1, 514)]}),
    ("domains_add", {"profile": 1, "entries": [f"a{i}.example.org" for i in range(1001)]}),
])
def test_a_batch_over_its_limit_is_invalid_before_the_body(op, args):
    codec = MethodCodec(getattr(routing_api.Api, op), owner=routing_api.__name__)
    with pytest.raises(ApiError) as e:
        codec.decode_params(args)
    assert e.value.name == "invalid"


def test_the_job_number_stays_inside_the_record(make):
    w = make(base_link=None)
    got = _accept(w)
    assert JOB not in json.dumps(got.__dict__, default=str)
    assert json.loads(w.rt._core.store.get(KEY))["job"] == JOB



def test_a_long_tail_of_the_step_fits_the_event(make):
    w = make(base_link=None)
    w.route.host.reset("route.provision_result").answer_with(
        "route.provision_result", lambda job: Provisioned(step="apt", ran=Ran(end="refused", why="exit", text="x" * 1000)))
    _accept(w)
    w.tick(TICK)
    (e,) = seen(w, EVT)
    assert e.variant == "failed" and len(e.fields["os"]) <= OS_TEXT_MAX
    assert len(_engine(w).deploy.detail) > OS_TEXT_MAX, "в записи хвост не урезан до слова события"


def test_a_busy_lock_on_the_job_number_still_wakes_the_tick_and_says_once(make):
    w = make(base_link=None)
    store = w.rt._core.store
    put = store.put

    def put_busy(key, value):
        if key == KEY and JOB in value:
            raise WriteBusy("DUMMY")
        return put(key, value)
    store.put = put_busy
    w.layers["routing"].sched.requests.clear()
    with w.as_(1), pytest.raises(Exception):
        w.rt.provision()
    store.put = put
    assert ("wake", TICK, 0, 0) in w.layers["routing"].sched.requests
    assert w.tick(TICK) is not None and seen(w, EVT) == [], "запись моложе вызова запуска судится"
    w.clock.shift(seconds=200)
    for _ in range(3):
        w.tick(TICK)
    assert _variants(w) == ["done"]


@pytest.mark.parametrize("back, said", [(1, []), (3600, ["done"])])
def test_a_clock_set_back_does_not_keep_a_record_without_a_number_young(make, back, said):
    """Подводка на секунду записи не старит, перевод на час ждать не заставляет."""
    w = make(base_link=None)
    _accept(w)
    store = w.rt._core.store
    store.put(KEY, store.get(KEY).replace(JOB, ""))
    w.clock.turn(-back)
    w.tick(TICK)
    assert _variants(w) == said


def test_a_tick_between_the_accept_and_the_job_number_says_once(make):
    w = make(base_link=None)
    start = w.route.host

    def start_and_tick(keepalive):
        w.tick(TICK)                                 # ход такта, пока вызов запуска ещё идёт
        return Started(job=JOB)
    start.reset("route.provision").answer_with("route.provision", w.route._logged("route.provision", start_and_tick))
    _accept(w)
    assert seen(w, EVT) == []
    w.tick(TICK)
    w.tick(TICK)
    assert _variants(w) == ["done"]


def test_busy_wakes_the_tick(make):
    w = make(base_link=None)
    _accept(w)
    w.layers["routing"].sched.requests.clear()
    with w.as_(1), pytest.raises(ApiError):
        w.rt.provision()
    assert ("wake", TICK, 0, 0) in w.layers["routing"].sched.requests
