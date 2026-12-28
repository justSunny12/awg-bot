"""Операции службы хоста по ролям хоста: у службы хоста шлюза операций сервера нет, и наоборот.

Служба хоста — единственная часть с правами root. Операция другой роли — `unknown_op`, как операция,
которой нет: исполнитель не зовётся, на хосте ничего не происходит. Перечень ролей модуля (`SERVED`
договора) обязан покрыть договор целиком; модуль без операций роли в её сборку не входит.

Цена ошибки: агент шлюза (ошибка разводки или чужой код под его пользователем) ставит таблицу
файервола сервера с запретом входа, заводит интерфейс сервера или пакеты; забытая в перечне
операция пропадает у обеих ролей.
"""
from __future__ import annotations

import gc
import importlib
import os

import pytest

from awgbot.core import dispatch
from awgbot.core.job import api as job_api
from awgbot.core.os.base import ROLES, Built
from awgbot.proto import owners
from awgbot.proto.ops import ops_of
from tests5.core.iface import _make as mk
from tests5.kit.core import contract, outcome

GATEWAY_FORBIDDEN = ["fw.host_put", "iface.define", "iface.peer_put", "route.provision", "files.export",
                     "update.restore"]
SERVER_FORBIDDEN = ["link.gw_join", "lan.feed_put", "fw.gw_set_put", "route.gw_policy_put",
                    "iface.peer_endpoint_live", "iface.rebind"]


def _open_fds() -> int:
    return len(os.listdir("/dev/fd"))


def _refused_untouched(system, caller, op):
    opened: list[int] = []

    def fd():
        opened.append(contract.scratch_fd())
        return opened[-1]
    try:
        args = contract.sample_args(op, fd=fd)
        caller.hello()
        before = (len(system.calls()), system.tree("/"))
        gc.collect()                          # мусор соседних тестов закрыл бы свои дескрипторы между замерами
        fds = _open_fds()
        err = caller.refused(op, **args)
        assert _open_fds() <= fds, f"{op}: присланный дескриптор остался открытым у службы хоста"
    finally:
        for one in opened:
            os.close(one)
    assert err.name == "unknown_op", err
    assert (len(system.calls()), system.tree("/")) == before, f"{op} тронул хост"


@pytest.mark.parametrize("op", GATEWAY_FORBIDDEN)
def test_server_operations_are_unknown_to_the_gateway_host_service(core_system, core_gateway, core_as, op):
    _refused_untouched(core_system, core_as("agent"), op)


@pytest.mark.parametrize("op", SERVER_FORBIDDEN)
def test_gateway_operations_are_unknown_to_the_server_host_service(core_system, core_as, op):
    _refused_untouched(core_system, core_as("agent"), op)


@pytest.mark.parametrize("module", contract.MODULES)
def test_every_module_gives_each_contract_operation_to_a_role(module):
    served = importlib.import_module(f"awgbot.core.{module}.api").SERVED
    assert set(served) == set(ROLES)
    api = importlib.import_module(f"awgbot.core.{module}.api").Api
    assert frozenset().union(*served.values()) == frozenset(ops_of(api, module))


def _job(served, **steps) -> Built:
    return Built("job", job_api.Api, object(), served, **steps)


@pytest.mark.parametrize("served", [{"server": frozenset({"wait"}), "gateway": frozenset({"wait"})},
                                    {"server": frozenset({"wait", "running", "stray"}), "gateway": frozenset()},
                                    {"server": frozenset({"wait", "running"})}],
                         ids=["op-without-role", "op-outside-contract", "one-role-only"])
def test_a_module_whose_roles_do_not_match_its_contract_does_not_assemble(served):
    with pytest.raises(ValueError):
        dispatch.assemble([_job(served)], role="server")


def test_a_module_that_names_no_roles_does_not_build():
    with pytest.raises(TypeError):
        Built("job", job_api.Api, object())                     # type: ignore[call-arg]


@pytest.mark.parametrize("role,absent", [("server", ("lan.lists_state", "net.socket")),
                                         ("gateway", ("files.export",))])
def test_a_module_without_operations_of_the_role_is_not_in_its_host_service(core_system, core_env, core_as,
                                                                            role, absent):
    core_env["AWG_CORE_ROLE"] = role
    for op in absent:
        assert core_as("agent").refused(op, **contract.sample_args(op)).name == "unknown_op", op


def test_a_module_with_an_empty_role_takes_no_life_steps():
    calls: list[str] = []
    steps = {name: (lambda n=name: calls.append(n)) for name in ("restore", "settle", "check", "stop")}
    core = dispatch.assemble([_job({"server": frozenset(), "gateway": frozenset({"wait", "running"})}, **steps)],
                             role="server")
    core.restore(), core.settle(), core.check(), core.stop()
    assert calls == []


def test_a_registry_record_of_the_other_role_does_not_break_the_server_assembly(core_system, core_as):
    """Запись реестра об операции шлюза (`fw.gw_table` открыта терминалу) законна и у сборки сервера."""
    reg = owners.load()
    assert "cli" in reg.op_clients("fw").get("fw.gw_table", frozenset())
    agent = core_as("agent")
    agent.hello()
    assert agent.refused("fw.gw_table").name == "unknown_op"
    # своя операция, закрытая классу, — по-прежнему отказ класса, а не «такой операции нет»
    cli = core_as("cli")
    cli.hello()
    err = cli.refused("iface.peer_put", **contract.sample_args("iface.peer_put"))
    outcome.assert_refusal(err, "denied", "class")


LINK = "awglink1"


@pytest.mark.parametrize("op", ["iface.peer_put", "iface.peer_del", "iface.peer_renew", "iface.rebuild"])
def test_peers_of_a_link_are_not_edited_through_iface(core_system, core_as, op):
    args = {k: v for k, v in contract.sample_args(op).items() if k != "iface"}
    mk.server(core_system, LINK, text=mk.conf_text())
    before = mk.conf(core_system, LINK)
    err = core_as("agent").refused(op, iface=LINK, **args)
    outcome.assert_refusal(err, "invalid", "link")
    assert err.data.get("path") == "iface", err
    assert mk.conf(core_system, LINK) == before, f"{op} переписал конфиг линка"
