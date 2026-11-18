"""`net.socket` — сокеты, которых процесс агента сам открыть не может, по закрытому перечню
назначений: пространство, вид сокета и что из адреса, порта и интерфейса называет вызывающий,
задаёт назначение.

Цена ошибки: назначение, принявшее лишнее (адрес у сокета аплинка, порт у зонда), — агент
открывает от root сокет, которого назначение не описывает; привилегированный порт процессу без
прав — агент слушает 53 или 22 в чужом пространстве; «пространства нет», отданное пустым
сокетом, — зонд кворума молча не работает.
"""
from __future__ import annotations

import pytest

from awgbot.core.net.model import PORT_FLOOR

from tests5.kit.core import outcome


@pytest.mark.parametrize("args, place, why", [
    ({"purpose": "quo_probe"}, "addr", "missing"),
    ({"purpose": "quo_probe", "addr": "192.0.2.10", "port": 40000}, "port", "extra"),
    ({"purpose": "quo_responder", "addr": "192.0.2.10", "port": 40000}, "iface", "missing"),
    ({"purpose": "guest_channel"}, "port", "missing"),
    ({"purpose": "guest_channel", "port": 40000, "addr": "192.0.2.10"}, "addr", "extra"),
    ({"purpose": "uplink_dns"}, "iface", "missing"),
    ({"purpose": "uplink_dns", "iface": "awgup", "addr": "192.0.2.10"}, "addr", "extra"),
])
def test_each_purpose_takes_exactly_what_it_asks(core_system, core_as, args, place, why):
    caller = core_as("agent")
    caller.hello()
    before = len(core_system.calls())
    err = caller.refused("net.socket", **args)
    outcome.assert_refusal(err, "invalid", why)
    assert str(err.data.get("path", "")).rsplit(".", 1)[-1] == place, err
    assert len(core_system.calls()) == before, "сокет не по форме дошёл до исполнения"


@pytest.mark.parametrize("args", [
    {"purpose": "guest_channel", "port": PORT_FLOOR - 1},
    {"purpose": "quo_responder", "addr": "192.0.2.10", "port": 53, "iface": "awg0"},
])
def test_a_privileged_port_is_refused(core_as, args):
    outcome.assert_refusal(core_as("agent").refused("net.socket", **args), "invalid", "privileged")


def test_a_purpose_off_the_list_is_refused_by_the_wire(core_as):
    with pytest.raises(Exception) as e:
        core_as("agent").raw("net.socket", {"purpose": "anything"})
    assert getattr(e.value, "name", None) == "invalid", e.value


def test_a_probe_without_its_space_is_a_named_failure_not_a_socket(core_as):
    """Пространства зондов нет (зонды не подняты) — `failed{no_ns}`; на хосте без входа в
    пространства вовсе — `unavailable{netns}`."""
    err = core_as("agent").refused("net.socket", purpose="quo_probe", addr="192.0.2.10")
    assert (err.name, err.data.get("why")) in {("failed", "no_ns"), ("unavailable", "netns")}, err
    outcome.check_refusal(err)


def test_an_interface_that_is_not_a_live_awg_one_is_failed_no_iface(core_system, core_as):
    core_system.program("awg", out="awg0\nawglink0\n", args=["show", "interfaces"])
    err = core_as("agent").refused("net.socket", purpose="uplink_dns", iface="eth0")
    outcome.assert_refusal(err, "failed", "no_iface")


@pytest.mark.parametrize("how", ["missing", "exit"])
def test_interfaces_that_cannot_be_asked_are_a_refusal_of_the_program_not_no_iface(core_system, core_as, how):
    """«Не узнать» живые интерфейсы — не «интерфейса нет»: отказ программы с её кодом."""
    if how == "missing":
        core_system.uninstall("awg")
    else:
        core_system.program("awg", code=1, err="Unable to access interface\n", args=["show", "interfaces"])
    err = core_as("agent").refused("net.socket", purpose="uplink_dns", iface="awg0")
    if how == "missing":
        outcome.assert_refusal(err, "unavailable", "program", program="awg")
    else:
        outcome.assert_refusal(err, "failed", "exit", program="awg", code=1)
