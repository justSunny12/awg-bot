"""Сторона хоста зондов кворума сервера: окружение вызовов, разбор исходов исполнителя, сокеты.

Цена ошибки: отказ службы хоста принят за «зондов нет», и сторона зондов поднимает их заново на каждом такте; отказ
исполнителя теряет код, и причина выключенного зонда не названа; ключи зонда попадают в исключение и в журнал.
"""
from __future__ import annotations

import base64
import logging

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.reserve.quorum._host import Core
from awgbot.agent.reserve.quorum.api import QuoRefused
from awgbot.core.model import Ran
from awgbot.core.zone.model import Probe, QuoEnv, QuoState
from awgbot.proto.types import IfName
from tests5.kit import FakeHost

PORT = 47110
OTHER_PORT = 47111
NAME = "awgqbh"
PRIV = base64.b64encode(b"\xa1" * 32).decode()
PSK = base64.b64encode(b"\xa2" * 32).decode()
PUB = base64.b64encode(b"\xa3" * 32).decode()
PROBE = Probe(addr="169.254.88.68", priv=PRIV, opts=(), peer_pub=PUB, psk=PSK, allowed="169.254.88.65",
              endpoint="203.0.113.7:51820")
ENV = QuoEnv(role="server", port=PORT)
TEXT = "DUMMY"


def _core() -> tuple[Core, FakeHost]:
    host = FakeHost()
    return Core(host, PORT), host


def _call(core: Core, op: str):
    return {"quo_state": lambda: core.quo_state(),
            "quo_up": lambda: core.quo_up(NAME, PROBE, OTHER_PORT),
            "quo_down": lambda: core.quo_down(NAME),
            "quo_wipe": lambda: core.quo_wipe(),
            "socket": lambda: core.socket("quo_probe", "169.254.88.68")}[op]()


def _host_op(op: str) -> str:
    return "net.socket" if op == "socket" else f"zone.{op}"


# ── окружение и аргументы ────────────────────────────────────────────────────

def test_every_zone_call_carries_the_server_env_and_its_own_arguments():
    core, host = _core()
    host.answer("zone.quo_state", QuoState(ns=False, ifaces=()))
    host.answer("zone.quo_up", Ran(end="ok", how="up"))
    host.answer("zone.quo_down", Ran(end="ok", how="done"))
    host.answer("zone.quo_wipe", Ran(end="ok", how="done"))
    core.quo_state()
    core.quo_up(NAME, PROBE, OTHER_PORT)
    core.quo_up(NAME, PROBE, None)
    assert core.quo_down(NAME) is None
    assert core.quo_wipe() is None
    assert host.calls_of("zone.quo_state") == [{"env": ENV}]
    assert host.calls_of("zone.quo_up") == [{"env": ENV, "name": NAME, "probe": PROBE, "port": OTHER_PORT},
                                            {"env": ENV, "name": NAME, "probe": PROBE, "port": None}]
    assert host.calls_of("zone.quo_down") == [{"env": ENV, "name": NAME}]
    assert host.calls_of("zone.quo_wipe") == [{"env": ENV}]


@pytest.mark.parametrize("how", ["up", "same"])
def test_quo_up_answers_how_the_interface_came_up(how):
    core, host = _core()
    host.answer("zone.quo_up", Ran(end="ok", how=how))
    assert core.quo_up(NAME, PROBE, None) == how


def test_quo_state_without_the_namespace_is_answered_as_it_is():
    core, host = _core()
    state = QuoState(ns=False, ifaces=())
    host.answer("zone.quo_state", state)
    assert core.quo_state() == state


# ── отказы исполнителя ───────────────────────────────────────────────────────

@pytest.mark.parametrize("why", ["conf_rejected", "arg_shape", "tool_missing", "netns", "link_down", "nft_rejected"])
def test_quo_up_refused_by_the_script_carries_its_code(why):
    core, host = _core()
    host.answer("zone.quo_up", Ran(end="refused", why=why, text=TEXT))
    with pytest.raises(QuoRefused) as e:
        core.quo_up(NAME, PROBE, None)
    assert (e.value.code, e.value.detail) == (why, TEXT)


def test_quo_down_refused_by_the_script_carries_its_code():
    core, host = _core()
    host.answer("zone.quo_down", Ran(end="refused", why="arg_missing", text=TEXT))
    with pytest.raises(QuoRefused) as e:
        core.quo_down(NAME)
    assert (e.value.code, e.value.detail) == ("arg_missing", TEXT)


@pytest.mark.parametrize("op", ["quo_up", "quo_down", "quo_wipe"])
def test_a_refusal_without_a_code_is_unknown(op):
    core, host = _core()
    # исход без кода кодек службы хоста не пропускает: ответ задан мимо его сверки
    host.answer_with(_host_op(op), lambda **_: Ran(end="refused", text=TEXT))
    with pytest.raises(QuoRefused) as e:
        _call(core, op)
    assert e.value.code == "unknown"


@pytest.mark.parametrize("op", ["quo_up", "quo_down", "quo_wipe"])
def test_a_script_cut_by_the_deadline_is_refused_timeout(op):
    core, host = _core()
    host.answer(_host_op(op), Ran(end="timeout", text=TEXT))
    with pytest.raises(QuoRefused) as e:
        _call(core, op)
    assert (e.value.code, e.value.detail) == ("timeout", TEXT)


# ── «не узнать» ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("op, why", [("quo_state", "timeout"), ("quo_state", "spawn"), ("quo_up", "spawn"),
                                     ("quo_down", "spawn"), ("quo_wipe", "spawn"), ("socket", "no_ns")])
def test_a_host_refusal_goes_out_as_it_is(op, why):
    core, host = _core()
    host.refuse(_host_op(op), "failed", why=why)
    with pytest.raises(HostRefused) as e:
        _call(core, op)
    assert not isinstance(e.value, QuoRefused), "отказ службы хоста переодет в отказ исполнителя"
    assert (e.value.refusal.code, e.value.refusal.why) == ("failed", why)


# ── сокеты ───────────────────────────────────────────────────────────────────

def test_a_probe_socket_is_asked_with_the_address_only():
    core, host = _core()
    host.answer("net.socket", 7)
    assert core.socket("quo_probe", "169.254.88.68") == 7
    assert host.calls_of("net.socket") == [{"purpose": "quo_probe", "addr": "169.254.88.68", "port": None,
                                            "iface": None}]


def test_a_responder_socket_is_asked_with_address_port_and_interface():
    core, host = _core()
    host.answer("net.socket", 9)
    assert core.socket("quo_responder", "169.254.88.1", PORT, "awg0") == 9
    assert host.calls_of("net.socket") == [{"purpose": "quo_responder", "addr": "169.254.88.1", "port": PORT,
                                            "iface": "awg0"}]


# ── секреты ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("ran", [Ran(end="refused", why="conf_rejected", text=TEXT), Ran(end="timeout", text=TEXT),
                                 Ran(end="refused", text=TEXT)],
                         ids=["refused", "timeout", "unknown"])
def test_a_refusal_and_the_log_carry_no_probe_keys(ran, caplog):
    caplog.set_level(logging.DEBUG)
    core, host = _core()
    host.answer_with("zone.quo_up", lambda **_: ran)
    with pytest.raises(QuoRefused) as e:
        core.quo_up(NAME, PROBE, None)
    said = " ".join((str(e.value), repr(e.value), e.value.code, e.value.detail, caplog.text))
    assert PRIV not in said and PSK not in said, "ключ зонда вышел в отказ или в журнал"


# ── исход «прошло» без слова «как» ───────────────────────────────────────────

def test_quo_up_that_went_without_naming_how_is_not_taken_for_standing_the_same() -> None:
    core, host = _core()
    # такой исход кодек службы хоста не пропускает: ответ задан мимо его сверки
    host.answer_with("zone.quo_up", lambda **_: Ran(end="ok"))
    how = core.quo_up(IfName(NAME), PROBE, None)
    assert how == "up", "поднятие, о котором не сказано «как», сочтено прежним интерфейсом"
