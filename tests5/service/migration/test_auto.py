"""Второй интерфейс поднимается сам, когда ядро ждёт переезда: такт `migration.prepare` и сверка занятого имени.

Цена ошибки: подъём, оборванный перезапуском или сроком, оставляет сироту `awgN` или окно с неподнятым
интерфейсом; кнопка и такт поднимают два интерфейса разом; администратор получает два сообщения на один исход
или ни одного; такт повторяет отказ по кругу; молчание службы хоста блокирует кнопку.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.sched import OnStart
from awgbot.agent.migration.store import Store
from awgbot.agent.peers.model import Defined
from awgbot.core.job.model import Job
from awgbot.proto.errors import HostRefusal
from tests5.kit import refused

from ._make import MAIN, NEXT

PROTO = "DUMMY-PROTO-2"
JOB = "migration.prepare"
AWG2 = "awg2"


class Killed(BaseException):
    """Процесс агента остановлен посреди подъёма: ни одна ветка `except Exception` его не видит."""


def _needed(w) -> list:
    return [(e.variant, e.fields.get("why")) for e in w.mig_events.of("evt_migration_needed")]


def _defines(w) -> list:
    return [(c["iface"], c["subnet_prefix"]) for c in w.peers.api.calls_of("iface_define")]


def _taken(w):
    return Store(w.kernel).prep()


def _occupy(w, name=NEXT, *, retire=False):
    Store(w.kernel).prep_put(name, retire=retire)


def _exists(w, active="active"):
    """Служба хоста: конфиг уже был; `peers` отвечает по юниту."""
    def define(iface, subnet_prefix, port):
        if active != "active":
            from awgbot.proto.errors import ApiError
            raise ApiError("failed", {"why": "down", "active": active})
        made = w.peers._define(iface, subnet_prefix, port)
        return Defined(iface=made.iface, created=False, port=made.port)
    w.peers.api.reset("iface_define").answer_with("iface_define", define)


def _job_runs(w, on=True):
    w.host.reset("job.running").answer("job.running", (Job(id="0" * 16, kind="ifdefine", ran=None),) if on else ())


def _press(w, port=None, subnet=""):
    with w.admin_as():
        return w.migration.prepare(port, subnet)


def _press_refused(w):
    with w.admin_as():
        return refused(w.migration.prepare, None, "")


def _silent(op="iface.heads"):
    return HostRefused(HostRefusal(op=op, code="unavailable", why="absent"))


@pytest.fixture
def g2(make):
    w = make(supply=(2, PROTO))
    w.events("migration").clear()
    return w


# ── такт ─────────────────────────────────────────────────────────────────────

def test_the_tick_runs_once_after_the_start_and_acts_on_the_host(g2):
    job = g2.sched("migration").jobs[JOB]
    assert isinstance(job.when, OnStart) and job.when.delay > 0 and job.acts == "host"


def test_a_fresh_preparation_says_ready_once_and_clears_the_name(g2):
    assert g2.tick(JOB) is None
    assert _defines(g2) == [(NEXT, _defines(g2)[0][1])] and _needed(g2) == [("ready", None)]
    assert _taken(g2) == ("", False) and g2.migration.state().stage == "prepared"
    g2.tick(JOB)
    assert len(_defines(g2)) == 1 and len(_needed(g2)) == 1


def test_the_start_step_repeats_ready_and_is_silent_without_a_window(g2):
    g2.start("migration")
    assert _needed(g2) == [], "шаг старта говорит за такт"
    g2.tick(JOB)
    g2.rebuild()
    g2.start("migration")
    g2.tick(JOB)
    assert _needed(g2) == [("ready", None)] and len(_defines(g2)) == 1


def test_nothing_is_prepared_under_the_same_generation(make):
    same = make(supply=(1, PROTO))
    assert same.tick(JOB) is None and _defines(same) == []


def test_a_lasting_refusal_is_said_once_and_the_button_still_defines(g2):
    g2.peers.api.reset("iface_define").refuse(
        "iface_define", "failed", {"why": "script", "end": "refused", "ran_why": "exit", "detail": ""})
    assert g2.tick(JOB) is not None and _needed(g2) == [], "отказ с занятым именем сказан до сверки"
    assert g2.tick(JOB) is None
    assert _needed(g2) == [("interface_pending", "script")] and _taken(g2) == ("", False)
    assert g2.migration.state().stage == "off"
    _press_refused(g2)
    assert JOB in g2.sched("migration").pending, "отказ кнопки с занятым именем не разбудил такт"
    g2.tick(JOB)
    g2.tick(JOB)
    assert len(_defines(g2)) == 2 and len(_needed(g2)) == 1, "кнопке — второе сообщение или такт повторил подъём"
    g2.rebuild()
    g2.tick(JOB)
    g2.tick(JOB)
    assert len(_defines(g2)) == 3, "следующий старт процесса не попробовал снова"


def test_a_refusal_before_the_name_is_said_at_once(g2):
    g2.peers.api.reset("heads").answer("heads", [])
    g2.peers.api.reset("ifaces").answer("ifaces", [g2.peers._iface(MAIN, "main")])
    from awgbot.agent.peers.model import Head
    g2.peers.api.reset("heads").answer("heads", [
        Head(name=f"awg{i}", port=None, table_off=False, joining=False, addrs=(f"192.{i}.2.1/24",))  # type: ignore[arg-type]
        for i in range(1, 10)])
    assert g2.tick(JOB) is None and _needed(g2) == [("interface_pending", "no_name")] and _defines(g2) == []


def test_a_silent_host_is_only_read_again(g2):
    _occupy(g2)
    g2.peers.api.reset("heads").raises("heads", _silent())
    assert g2.tick(JOB) is not None and g2.tick(JOB) is not None
    assert _defines(g2) == [] and _needed(g2) == [] and _taken(g2) == (NEXT, False)
    assert g2.peers.api.calls_of("iface_retire") == [] and "host.awg_gen_put" not in g2.host.ops()
    e = _press_refused(g2)
    assert (e.name, e.data.get("op")) == ("unavailable", "iface.heads")


def test_the_button_holding_the_lock_keeps_the_tick_aside(g2):
    ran: list = []

    def define(iface, subnet_prefix, port):
        ran.append(g2.tick(JOB))
        ran.append(g2.migration.state())
        return g2.peers._define(iface, subnet_prefix, port)
    g2.peers.api.reset("iface_define").answer_with("iface_define", define)
    _press(g2)
    assert ran[0] is None and (ran[1].stage, ran[1].blocked) == ("preparing", "preparing")
    assert g2.tick(JOB) is None and len(_defines(g2)) == 1 and _needed(g2) == []


def test_a_press_during_the_tick_is_refused_as_preparing(g2):
    seen: dict = {}

    def define(iface, subnet_prefix, port):
        seen["press"] = _press_refused(g2)
        return g2.peers._define(iface, subnet_prefix, port)
    g2.peers.api.reset("iface_define").answer_with("iface_define", define)
    g2.tick(JOB)
    assert (seen["press"].data["why"], seen["press"].data["blocked"]) == ("blocked", "preparing")
    assert len(_defines(g2)) == 1


# ── сверка занятого имени ────────────────────────────────────────────────────

def test_row_2_a_name_already_among_the_interfaces_is_dropped(w):
    _occupy(w, MAIN)
    assert _press(w).interface == NEXT and _taken(w) == ("", False)


def test_row_3_a_running_job_refuses_as_preparing_and_the_name_stays(w):
    _occupy(w)
    w.peers.conf(NEXT)
    _job_runs(w)
    e = _press_refused(w)
    assert (e.data["why"], e.data["blocked"]) == ("blocked", "preparing")
    assert _taken(w) == (NEXT, False) and _defines(w) == [] and w.migration.state().stage == "off"


def test_row_4_no_conf_drops_the_name_and_a_fresh_one_goes(w):
    _occupy(w, AWG2)
    assert _press(w).interface == NEXT and _defines(w)[0][0] == NEXT


def test_row_5_a_ready_conf_with_a_live_unit_becomes_the_window_with_its_values(make):
    w = make(supply=(2, PROTO))
    _occupy(w)
    w.peers.conf(NEXT, "198.51.100", 51900)
    _exists(w)
    got = _press(w, 52000, "10.9.9")
    assert (got.interface, got.subnet_prefix, got.port) == (NEXT, "198.51.100", 51900)
    assert _defines(w) == [(NEXT, "198.51.100")] and w.peers.api.calls_of("iface_define")[0]["port"] is None
    assert "host.awg_gen_put" not in w.host.ops(), "доводка тронула цель поколения"


@pytest.mark.parametrize("active", ["inactive", "failed"])
def test_row_6_a_conf_with_a_dead_unit_is_retired_and_the_name_burns(w, active):
    _occupy(w)
    w.peers.conf(NEXT)

    def define(iface, subnet_prefix, port):
        if iface == NEXT:
            from awgbot.proto.errors import ApiError
            raise ApiError("failed", {"why": "down", "active": active})
        return w.peers._define(iface, subnet_prefix, port)
    w.peers.api.reset("iface_define").answer_with("iface_define", define)
    got = _press(w)
    assert w.peers.retired == [NEXT] and _taken(w) == ("", False)
    assert got.interface == AWG2 and w.migration.state().interface == AWG2, "имя не сгорело"


def test_an_activating_unit_is_like_a_running_job(w):
    _occupy(w)
    w.peers.conf(NEXT)
    _exists(w, "activating")
    e = _press_refused(w)
    assert e.data["blocked"] == "preparing" and w.peers.retired == [] and _taken(w) == (NEXT, False)


def test_a_conf_without_a_readable_address_is_retired(w):
    _occupy(w)
    w.peers.conf(NEXT, prefix="")
    _press(w)
    assert w.peers.retired == [NEXT] and _defines(w) == [(AWG2, _defines(w)[0][1])]


def test_a_name_marked_to_retire_is_only_retired(w):
    _occupy(w, retire=True)
    w.peers.conf(NEXT)
    _press(w)
    assert w.peers.retired == [NEXT] and [d[0] for d in _defines(w)] == [AWG2]


def test_a_name_marked_to_retire_without_a_conf_is_just_dropped(w):
    _occupy(w, retire=True)
    _press(w)
    assert w.peers.retired == [] and [d[0] for d in _defines(w)] == [NEXT]


# ── срок подъёма ─────────────────────────────────────────────────────────────

def _timeout(w):
    w.peers.api.reset("iface_define").refuse(
        "iface_define", "failed", {"why": "script", "end": "timeout", "ran_why": "", "detail": ""})


def test_a_define_past_its_term_is_retired_and_said_once(g2):
    _timeout(g2)
    assert g2.tick(JOB) is None
    assert g2.peers.retired == [NEXT] and _taken(g2) == ("", False)
    assert _needed(g2) == [("interface_pending", "timeout")]


def test_a_failed_retire_keeps_the_mark_and_the_word_waits_for_the_retire(g2):
    _timeout(g2)
    g2.peers.api.reset("iface_retire").raises("iface_retire", _silent("iface.retire"))
    assert g2.tick(JOB) is not None and _needed(g2) == []
    assert _taken(g2) == (NEXT, True)
    g2.peers.conf(NEXT)
    g2.peers.api.reset("iface_retire").answer_with("iface_retire", g2.peers._retire)
    assert g2.tick(JOB) is None
    assert g2.peers.retired == [NEXT] and _needed(g2) == [("interface_pending", "timeout")]
    assert len(_defines(g2)) == 1, "снятый по сроку подъём доводился"


# ── обрыв и перезапуск ───────────────────────────────────────────────────────

def _killed_mid_define(w):
    def die(iface, subnet_prefix, port):
        raise Killed()
    w.peers.api.reset("iface_define").answer_with("iface_define", die)
    with pytest.raises(Killed):
        w.tick(JOB)
    name, prefix = _defines(w)[0]
    return name, prefix


def test_a_cut_preparation_waits_for_the_job_and_then_becomes_the_window(g2):
    name, prefix = _killed_mid_define(g2)
    assert _taken(g2) == (name, False)
    g2.rebuild()
    _job_runs(g2)
    assert g2.migration.state().stage == "off", "после перезапуска замок держит занятое имя"
    e = _press_refused(g2)
    assert e.data["blocked"] == "preparing"
    assert g2.tick(JOB) is not None and len(_defines(g2)) == 1
    _job_runs(g2, False)
    g2.peers.conf(name, prefix)
    _exists(g2)
    assert g2.tick(JOB) is None
    assert _defines(g2)[-1] == (name, prefix) and _needed(g2) == [("ready", None)]
    assert g2.migration.state().stage == "prepared" and _taken(g2) == ("", False)


def test_a_cut_preparation_without_a_conf_starts_over_under_the_same_name(g2):
    name, _ = _killed_mid_define(g2)
    g2.rebuild()
    g2.peers.api.reset("iface_define").answer_with("iface_define", g2.peers._define)
    assert g2.tick(JOB) is None
    assert _defines(g2)[-1][0] == name and _needed(g2) == [("ready", None)]


def test_a_refusal_keeps_the_target_and_a_fresh_one_rewrites_it(make):
    from ._make import host_fake
    w = make(supply=(2, PROTO), host=host_fake(applied=1, target=None))
    _timeout(w)
    with w.admin_as():
        refused(w.migration.prepare, None, "")
    assert w.host.gen == {"applied": 1, "target": 2}, "отказ вернул цель поколения"
