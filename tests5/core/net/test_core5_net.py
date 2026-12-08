"""`net.socket` — сокеты, которых процесс агента сам открыть не может, по закрытому перечню
назначений: что из адреса, порта и интерфейса называет вызывающий, задаёт назначение.

Цена ошибки: назначение, принявшее лишнее (адрес у сокета аплинка), — агент открывает от root
сокет, которого назначение не описывает.
"""
from __future__ import annotations

import pytest

from tests5.kit.core import outcome


@pytest.mark.parametrize("args, place, why", [
    ({"purpose": "uplink_dns"}, "iface", "missing"),
    ({"purpose": "uplink_dns", "iface": "awgup", "addr": "192.0.2.10"}, "addr", "extra"),
])
def test_each_purpose_takes_exactly_what_it_asks(core_gateway, core_system, core_as, args, place, why):
    caller = core_as("agent")
    caller.hello()
    before = len(core_system.calls())
    err = caller.refused("net.socket", **args)
    outcome.assert_refusal(err, "invalid", why)
    assert str(err.data.get("path", "")).rsplit(".", 1)[-1] == place, err
    assert len(core_system.calls()) == before, "сокет не по форме дошёл до исполнения"


def test_a_purpose_off_the_list_is_refused_by_the_wire(core_gateway, core_as):
    with pytest.raises(Exception) as e:
        core_as("agent").raw("net.socket", {"purpose": "anything"})
    assert getattr(e.value, "name", None) == "invalid", e.value



def test_an_interface_that_is_not_a_live_awg_one_is_failed_no_iface(core_gateway, core_system, core_as):
    core_system.program("awg", out="awg0\nawglink0\n", args=["show", "interfaces"])
    err = core_as("agent").refused("net.socket", purpose="uplink_dns", iface="eth0")
    outcome.assert_refusal(err, "failed", "no_iface")


@pytest.mark.parametrize("how", ["missing", "exit"])
def test_interfaces_that_cannot_be_asked_are_a_refusal_of_the_program_not_no_iface(core_gateway, core_system, core_as, how):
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
