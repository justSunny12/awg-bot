"""Подъём окна переезда агентом на краях: хвост после записанного окна, причина, ждущая сверки, попытка кнопкой,
юнит, застрявший в подъёме, залежалая цель поколения, отказы службы хоста одной формой.

Цена ошибки: администратор получает «не поднялся» при поднятом окне, не получает ни одного сообщения или получает
два; такт поднимает второй интерфейс, о котором не просили; имя занято навсегда, а кнопка вечно отвечает
«поднимается»; включение переезда отказывает по цели, оставшейся от прежней подготовки; молчание названо там, где
служба хоста ответила.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.migration.store import Store
from awgbot.agent.peers.model import Defined, Head
from awgbot.core.host.model import AwgGen
from awgbot.core.job.model import Job
from awgbot.core.iface.model import DEFINE_S
from awgbot.proto.errors import ApiError, HostRefusal
from tests5.kit import refused

from ._make import NEXT

PROTO = "DUMMY-PROTO-2"
JOB = "migration.prepare"
AWG2 = "awg2"


def _needed(w) -> list:
    return [(e.variant, e.fields.get("why")) for e in w.mig_events.of("evt_migration_needed")]


def _defines(w) -> list:
    return [c["iface"] for c in w.peers.api.calls_of("iface_define")]


def _taken(w):
    return Store(w.kernel).prep()


def _press(w, port=None, subnet=""):
    with w.admin_as():
        return w.migration.prepare(port, subnet)


def _press_refused(w):
    with w.admin_as():
        return refused(w.migration.prepare, None, "")


def _silent(op):
    return HostRefused(HostRefusal(op=op, code="unavailable", why="absent"))


def _timeout(w):
    w.peers.api.reset("iface_define").refuse(
        "iface_define", "failed", {"why": "script", "end": "timeout", "ran_why": "", "detail": ""})


def _gen_back(w):
    w.host.reset("host.awg_gen").answer_with(
        "host.awg_gen", lambda: AwgGen(applied=w.host.gen["applied"], target=w.host.gen["target"],  # type: ignore[arg-type]
                                       module_built=""))


def _portless(w):
    """Служба хоста подняла окно, а чтение его параметров не удалось: порт в ответе `peers` — итог задания."""
    def define(iface, subnet_prefix, port):
        made = w.peers._define(iface, subnet_prefix, port)
        got = 51777 if port is None else port
        return Defined(iface=replace(made.iface, port=got), created=True, port=got)
    w.peers.api.reset("iface_define").answer_with("iface_define", define)
    w.peers.api.reset("params").raises("params", _silent("iface.params"))


@pytest.fixture
def g2(make):
    w = make(supply=(2, PROTO))
    w.events("migration").clear()
    return w


# ── хвост после записанного окна ─────────────────────────────────────────────

def test_a_window_whose_port_is_not_read_is_said_ready(g2):
    _portless(g2)
    assert g2.tick(JOB) is None
    assert _needed(g2) == [("ready", None)] and g2.migration.state().stage == "prepared"
    assert g2.peers.api.calls_of("params") == []


@pytest.mark.parametrize("port, want", [(None, 51777), (52000, 52000)])
def test_the_button_takes_the_port_of_the_answer_or_its_own(g2, port, want):
    _portless(g2)
    got = _press(g2, port)
    assert (got.interface, got.port) == (NEXT, want) and g2.peers.api.calls_of("params") == []


# ── причина, ждущая сверки ───────────────────────────────────────────────────

def test_a_waiting_reason_is_said_when_the_settling_fails_loudly(g2):
    _timeout(g2)
    g2.peers.api.reset("iface_retire").raises("iface_retire", _silent("iface.retire"))
    assert g2.tick(JOB) is not None and _needed(g2) == []
    g2.peers.conf(NEXT)
    g2.peers.api.reset("heads").raises("heads", HostRefused(HostRefusal(op="iface.heads", code="failed", why="read")))
    assert g2.tick(JOB) is None
    assert _needed(g2) == [("interface_pending", "timeout")]


def test_an_unread_generation_changes_nothing_and_ready_is_not_lost(g2):
    Store(g2.kernel).prep_put(NEXT)
    g2.peers.conf(NEXT, "198.51.100", 51900)

    def define(iface, subnet_prefix, port):
        made = g2.peers._define(iface, subnet_prefix, port)
        return Defined(iface=made.iface, created=False, port=made.port)
    g2.peers.api.reset("iface_define").answer_with("iface_define", define)
    g2.host.reset("host.awg_gen").refuse("host.awg_gen", "unavailable", why="connect")
    assert g2.tick(JOB) is not None
    assert _defines(g2) == [] and _taken(g2) == (NEXT, False) and g2.migration.state().stage == "off"
    _gen_back(g2)
    assert g2.tick(JOB) is None
    assert _needed(g2) == [("ready", None)] and g2.migration.state().stage == "prepared"


def test_a_button_that_settles_the_name_drops_the_waiting_reason(g2):
    _timeout(g2)
    g2.peers.api.reset("iface_retire").raises("iface_retire", _silent("iface.retire"))
    g2.tick(JOB)
    assert _taken(g2) == (NEXT, True)
    g2.peers.api.reset("iface_retire").answer_with("iface_retire", g2.peers._retire)
    g2.peers.api.reset("heads").answer("heads", [
        Head(name=f"awg{i}", port=None, table_off=False, joining=False, addrs=(f"192.0.{i}.1/24",))  # type: ignore[arg-type]
        for i in range(1, 10)])
    assert _press_refused(g2).data["why"] == "no_name"
    assert g2.peers.retired == [NEXT]
    assert g2.tick(JOB) is None and _needed(g2) == [], "такт сказал причину исхода, который разобрала кнопка"


# ── попытка кнопкой ──────────────────────────────────────────────────────────

def test_a_fresh_try_by_the_button_is_not_repeated_by_the_tick(g2):
    g2.peers.api.reset("iface_define").refuse(
        "iface_define", "failed", {"why": "script", "end": "refused", "ran_why": "exit", "detail": ""})
    _press_refused(g2)
    assert _taken(g2)[0] == NEXT
    for _ in range(3):
        g2.tick(JOB)
    assert _defines(g2) == [NEXT] and _needed(g2) == [] and _taken(g2) == ("", False)


# ── юнит, застрявший в подъёме ───────────────────────────────────────────────

def _rising(w):
    Store(w.kernel).prep_put(NEXT)
    w.peers.conf(NEXT)

    def define(iface, subnet_prefix, port):
        if iface == NEXT:
            raise ApiError("failed", {"why": "down", "active": "activating"})
        return w.peers._define(iface, subnet_prefix, port)
    w.peers.api.reset("iface_define").answer_with("iface_define", define)


def test_a_unit_rising_past_the_term_without_a_job_is_retired_and_said_once(g2):
    _rising(g2)
    assert g2.tick(JOB) is not None
    g2.clock.shift(seconds=DEFINE_S - 1)
    assert g2.tick(JOB) is not None and g2.peers.retired == []
    assert _press_refused(g2).data["why"] == "preparing"
    g2.clock.shift(seconds=1)
    assert g2.tick(JOB) is None
    assert g2.peers.retired == [NEXT] and _taken(g2) == ("", False)
    assert _needed(g2) == [("interface_pending", "timeout")]
    g2.tick(JOB)
    assert len(_needed(g2)) == 1 and AWG2 not in _defines(g2), "после «не поднялся» такт поднял сам"


def test_a_running_job_starts_the_term_over(g2):
    _rising(g2)
    g2.tick(JOB)
    g2.clock.shift(seconds=DEFINE_S - 1)
    g2.host.reset("job.running").answer("job.running", (Job(id="0" * 16, kind="ifdefine", ran=None),))
    assert g2.tick(JOB) is not None
    g2.host.reset("job.running").answer("job.running", ())
    g2.tick(JOB)
    g2.clock.shift(seconds=DEFINE_S - 1)
    assert g2.tick(JOB) is not None and g2.peers.retired == []


def test_the_button_past_the_term_retires_and_goes_on_under_the_next_name(g2):
    _rising(g2)
    g2.tick(JOB)
    g2.clock.shift(seconds=DEFINE_S)
    assert _press(g2).interface == AWG2 and g2.peers.retired == [NEXT]
    assert g2.tick(JOB) is None and _needed(g2) == [], "исход, разобранный кнопкой, сказан такту"


# ── цель поколения ───────────────────────────────────────────────────────────

def test_an_unread_generation_file_refuses_before_the_name(make):
    w = make()
    w.host.reset("host.awg_gen").refuse("host.awg_gen", "failed", why="read")
    e = _press_refused(w)
    assert (e.name, e.data.get("op")) == ("unavailable", "host.awg_gen")
    assert _taken(w) == ("", False) and _defines(w) == []


# ── отказы службы хоста ──────────────────────────────────────────────────────

@pytest.mark.parametrize("error, want", [
    (HostRefused(HostRefusal(op="iface.heads", code="failed", why="read")), "script"),
    (ApiError("unavailable", {"via": "core", "op": "iface.heads", "code": "failed", "why": "read"}), "script"),
    (HostRefused(HostRefusal(op="iface.heads", code="limit", why="confs")), "script"),
    (HostRefused(HostRefusal(op="iface.heads", code="unavailable", why="absent")), "unavailable"),
    (HostRefused(HostRefusal(op="iface.heads", code="unavailable", why="io")), "unavailable"),
    (ApiError("unavailable", {"via": "core", "op": "iface.heads", "code": "unavailable", "why": "connect"}),
     "unavailable"),
])
def test_only_silence_is_called_silence(g2, error, want):
    g2.peers.api.reset("heads").raises("heads", error)
    assert g2.tick(JOB) is None
    assert _needed(g2) == [("interface_pending", want)] and _defines(g2) == []


def test_a_define_refusal_has_one_form_whether_fresh_or_settled(w):
    w.peers.api.reset("iface_define").raises(
        "iface_define", HostRefused(HostRefusal(op="iface.define", code="failed", why="exit")))
    fresh = _press_refused(w)
    assert _taken(w)[0] == NEXT
    w.peers.conf(NEXT)
    settled = _press_refused(w)
    assert fresh.data["why"] == "script" and (fresh.name, fresh.data) == (settled.name, settled.data)


def test_a_silent_systemd_is_only_read_again(g2):
    Store(g2.kernel).prep_put(NEXT)
    g2.peers.conf(NEXT)
    g2.peers.api.reset("iface_define").raises(
        "iface_define", HostRefused(HostRefusal(op="unit.iface_state", code="unavailable")))
    assert g2.tick(JOB) is not None and g2.tick(JOB) is not None
    assert _needed(g2) == [] and g2.peers.retired == [] and _taken(g2) == (NEXT, False)
    e = _press_refused(g2)
    assert (e.data["why"], e.data["host"]["op"], e.data["host"]["code"]) == ("script", "unit.iface_state", "unavailable")


@pytest.mark.parametrize("silent", ["job.running", "host.awg_gen"])
def test_a_silent_host_service_leaves_everything_as_is(g2, silent):
    if silent == "job.running":
        Store(g2.kernel).prep_put(NEXT)
    g2.host.reset(silent).refuse(silent, "unavailable", why="absent")
    assert g2.tick(JOB) is not None and g2.tick(JOB) is not None
    assert _defines(g2) == [] and g2.peers.api.calls_of("iface_retire") == [] and _needed(g2) == []
    assert "host.awg_gen_put" not in g2.host.ops()


# ── гашение, срезанное по сроку ──────────────────────────────────────────────

@pytest.mark.parametrize("code, why", [("failed", "timeout"), ("timeout", "unit")], ids=["refused", "unit-cut"])
def test_a_retire_cut_by_the_unit_term_is_said_like_a_refused_retire_and_keeps_the_name(g2, code, why):
    """Срез остановки юнита (`timeout{why: unit}`) — ответ службы хоста, а не её молчание: такт говорит
    причину, как у отказавшего гашения, имя остаётся занятым до гашения сверкой."""
    Store(g2.kernel).prep_put(NEXT, retire=True)
    g2.peers.conf(NEXT)
    g2.peers.api.reset("iface_retire").raises(
        "iface_retire", HostRefused(HostRefusal(op="iface.retire", code=code, why=why)))  # type: ignore[arg-type]
    assert g2.tick(JOB) is None
    assert _needed(g2) == [("interface_pending", "script")] and _taken(g2) == (NEXT, True)
