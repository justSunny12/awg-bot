"""Подъём окна переезда агентом: пределы повторов и одно сообщение на исход в любой жизни процесса.

Цена ошибки: окно поднято, а «готово» не приходит; имя прежнего процесса отказывает на каждом ходе, и администратор
не узнаёт об этом ни в эту жизнь, ни в следующие; молчание systemd гоняет подъём на хосте раз в минуту вечно;
обрыв соединения посреди чтения называется отказом скрипта и кончает сверку; отказ кнопки и уведомление такта об
одном исходе приходят оба.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.migration.store import Store
from awgbot.agent.peers.model import Head
from awgbot.core.iface.model import DEFINE_S
from awgbot.proto.errors import ApiError, HostRefusal
from tests5.kit import refused

from ._make import MAIN, NEXT

PROTO = "DUMMY-PROTO-2"
JOB = "migration.prepare"
AWG2 = "awg2"
STEP = 60


def _needed(w) -> list:
    return [(e.variant, e.fields.get("why")) for e in w.mig_events.of("evt_migration_needed")]


def _defines(w) -> list:
    return [c["iface"] for c in w.peers.api.calls_of("iface_define")]


def _taken(w):
    return Store(w.kernel).prep()


def _press_refused(w, subnet=""):
    with w.admin_as():
        return refused(w.migration.prepare, None, subnet)


def _unit_silent():
    return HostRefused(HostRefusal(op="unit.iface_state", code="unavailable"))


def _script_refused():
    return ApiError("failed", {"why": "script", "end": "refused", "ran_why": "exit", "detail": ""})


@pytest.fixture
def g2(make):
    w = make(supply=(2, PROTO))
    w.events("migration").clear()
    return w


@pytest.fixture
def old(g2):
    """Имя занято прежним процессом: конфиг под ним есть, в этой жизни такт ещё не говорил."""
    Store(g2.kernel).prep_put(NEXT)
    g2.peers.conf(NEXT)
    return g2


# ── окно поднято — «готово» ──────────────────────────────────────────────────

def test_a_window_up_after_a_refused_settling_is_said_ready(old):
    def define(iface, subnet_prefix, port):
        old.peers._define(iface, subnet_prefix, port)
        raise _script_refused()
    old.peers.api.reset("iface_define").answer_with("iface_define", define)
    assert old.tick(JOB) is None
    assert _needed(old) == [("ready", None)] and old.migration.state().stage == "prepared"


# ── громкий отказ сверки под именем прежнего процесса ────────────────────────

def test_a_loud_settling_refusal_of_an_old_name_is_said_once(old):
    old.peers.api.reset("iface_define").raises("iface_define", _script_refused())
    assert old.tick(JOB) is None
    assert _needed(old) == [("interface_pending", "script")] and _taken(old) == (NEXT, False)
    e = _press_refused(old)
    assert e.data["why"] == "script"
    assert old.tick(JOB) is None
    assert _needed(old) == [("interface_pending", "script")], "второе сообщение об одном исходе"


def test_a_loud_retire_refusal_of_an_old_name_is_said_once(g2):
    Store(g2.kernel).prep_put(NEXT, retire=True)
    g2.peers.conf(NEXT)
    g2.peers.api.reset("iface_retire").refuse("iface_retire", "failed", {"why": "disable"})
    assert g2.tick(JOB) is None
    assert _needed(g2) == [("interface_pending", "script")] and _taken(g2) == (NEXT, True)
    assert g2.tick(JOB) is None and len(_needed(g2)) == 1


# ── молчание systemd о юните — тем же сроком, что застрявший подъём ──────────

def _systemd_silent_for(w, name=NEXT):
    real = w.peers._define

    def define(iface, subnet_prefix, port):
        if iface == name:
            raise _unit_silent()
        return real(iface, subnet_prefix, port)
    w.peers.api.reset("iface_define").answer_with("iface_define", define)


def test_a_silent_systemd_is_retried_only_within_the_term(old):
    _systemd_silent_for(old)
    rounds = DEFINE_S // STEP
    for _ in range(rounds):
        assert old.tick(JOB) is not None
        old.clock.shift(seconds=STEP)
    assert old.peers.retired == [] and _defines(old) == [NEXT] * rounds
    assert old.tick(JOB) is None
    assert old.peers.retired == [NEXT] and _defines(old) == [NEXT] * (rounds + 1) + [AWG2]
    assert _needed(old) == [("ready", None)] and _taken(old) == ("", False)


def test_a_silent_systemd_past_the_term_then_only_retires(old):
    _systemd_silent_for(old)
    old.tick(JOB)
    old.clock.shift(seconds=DEFINE_S)
    old.peers.api.reset("iface_retire").raises(
        "iface_retire", HostRefused(HostRefusal(op="iface.retire", code="unavailable", why="absent")))
    assert old.tick(JOB) is not None
    assert _taken(old) == (NEXT, True) and _defines(old) == [NEXT, NEXT]
    old.clock.shift(seconds=STEP)
    assert old.tick(JOB) is not None
    assert _defines(old) == [NEXT, NEXT], "погашенное по сроку снова доводится"


# ── обрыв соединения посреди вызова — молчание ───────────────────────────────

def test_a_broken_connection_during_settling_is_silence(old):
    old.peers.api.reset("heads").raises(
        "heads", HostRefused(HostRefusal(op="iface.heads", code="unavailable", why="io")))
    assert old.tick(JOB) is not None and old.tick(JOB) is not None
    assert _needed(old) == [] and _taken(old) == (NEXT, False) and _defines(old) == []


# ── отказ кнопки до имени — попытка этой жизни ───────────────────────────────

def _no_name(w):
    w.peers.api.reset("ifaces").answer("ifaces", [w.peers._iface(MAIN, "main")])
    w.peers.api.reset("heads").answer("heads", [
        Head(name=f"awg{i}", port=None, table_off=False, joining=False, addrs=(f"192.{i}.2.1/24",))  # type: ignore[arg-type]
        for i in range(1, 10)])


def _no_subnet(w):
    # свободной нет нигде в частных диапазонах: перебор шире «следующей после основной» иначе нашёл бы её
    w.peers.api.reset("ifaces").answer("ifaces", [w.peers._iface(MAIN, "main")])
    w.peers.api.reset("heads").answer("heads", [
        Head(name="wg1", port=None, table_off=False, joining=False,  # type: ignore[arg-type]
             addrs=("10.0.0.1/8", "172.16.0.1/12", "192.168.0.1/16"))])


@pytest.mark.parametrize("cut, why", [(_no_name, "no_name"), (_no_subnet, "subnet")])
def test_a_button_refusal_before_the_name_is_not_said_again_by_the_tick(g2, cut, why):
    cut(g2)
    assert _press_refused(g2).data["why"] == why
    assert g2.tick(JOB) is None
    assert _needed(g2) == [] and _defines(g2) == []


def test_a_wrong_subnet_from_the_button_leaves_the_tick_its_own_try(g2):
    assert _press_refused(g2, "999.1.1").data["why"] == "subnet"
    assert g2.tick(JOB) is None
    assert _defines(g2) == [NEXT] and _needed(g2) == [("ready", None)]
