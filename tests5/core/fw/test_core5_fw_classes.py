"""Классы клиентов операций `fw`, `route`, `dns` и отсутствие обвязки хоста 4.2.x в договоре.

Терминал (`cli`, root при остановленном агенте, шаг S8 переходного пакета) читает готовность
таблиц службы хоста: стоит ли принятая таблица хоста с правилом входа из туннеля, принят ли
список блокировок и стоит ли он в ядре, стоит ли таблица транзита и перехват DNS. Больше ему
в этих модулях ничего не открыто.

Цена ошибки: чтение готовности, закрытое терминалу, — шаг S8 не может снять прежние ворота
SSH, правила iptables блокировок и прежнюю обвязку транзита (переезд застревает или снимает
защиту вслепую); действие, открытое терминалу или процессу открытия, — правка файервола хоста
мимо агента. Операция приёма правил iptables или ворот 4.2 в договоре — прежняя обвязка живёт
в постоянном модуле, а снимать её должен один шаг переноса.
"""
from __future__ import annotations

import typing

import pytest

from awgbot.core.fw import model as FW
from awgbot.core.route import model as RT

from tests5.kit.core import contract, outcome

MODULES = ("fw", "route", "dns")
OPS = contract.all_ops(MODULES)
# чтения готовности таблиц: по ним установка узнаёт, что таблицы встали
READINESS = {"fw.host_accepted", "fw.host_state", "fw.drop_get", "fw.drop_live", "route.state",
             "dns.intercept_present"}
# всё, что в этих модулях открыто терминалу (реестр `[op.*]`)
# единственное действие, открытое терминалу: запрет на закрытые устройства восстановленной копии, пока агент стоит
CLI_ACTS = {"fw.drop_put"}
CLI = READINESS | CLI_ACTS | {"fw.host_set", "fw.gw_table", "fw.gw_forward", "fw.gw_local"}
CLI_OPS = sorted(op for op in OPS if "cli" in contract.clients(op))


def test_the_terminal_gets_exactly_the_readiness_and_state_reads():
    assert set(CLI_OPS) == CLI, sorted(set(CLI_OPS) ^ CLI)
    assert READINESS <= set(CLI_OPS)


@pytest.mark.parametrize("op", sorted(CLI - CLI_ACTS), ids=sorted(CLI - CLI_ACTS))
def test_what_the_terminal_gets_is_a_read(op):
    assert contract.kind(op) == "read", f"{op} открыт терминалу, а это действие"


@pytest.mark.parametrize("op", OPS, ids=OPS)
def test_every_operation_is_the_agent_s_and_none_is_the_opening_process_s(op):
    assert "agent" in contract.clients(op) and "open" not in contract.clients(op), contract.clients(op)


@pytest.mark.parametrize("op", CLI_OPS, ids=CLI_OPS)
def test_a_terminal_read_reaches_the_executor_not_a_class_refusal(core_system, core_as, request, op):
    """Открытое терминалу доходит до исполнителя службы хоста роли операции: ответ по договору или
    предметный отказ (у модуля без тела — сбой исполнителя), но не `denied{why: class}` и не
    «операции нет»."""
    if contract.role_of(op) == "gateway":
        request.getfixturevalue("core_gateway")
    core_system.install("nft")
    core_system.install("iptables")
    try:
        got = core_as("cli").call(op, **contract.sample_args(op))
    except Exception as e:       # noqa: BLE001 — отказ провода любого вида, кроме класса
        assert getattr(e, "name", None) is not None, f"не отказ провода, а сбой стенда: {e!r}"
        assert (getattr(e, "name", None), getattr(e, "data", {}).get("why")) != ("denied", "class"), e
        assert getattr(e, "name", None) != "unknown_op", f"{op}: операции нет у службы хоста своей роли — {e}"
    else:
        outcome.check_answer(op, got)


# ── обвязки хоста 4.2.x в договоре нет ──────────────────────────────────────
GONE = ("fw.legacy_gate_drop", "fw.gw_env", "fw.gw_env_put", "iface.postup_drop", "dns.users_resolver")


@pytest.mark.parametrize("op", GONE)
def test_a_removed_operation_is_neither_in_the_contract_nor_in_the_registry(op):
    module, name = op.split(".")
    assert name not in contract.ops(module), f"{op} снова в договоре"
    assert op not in contract.registry_ops(), f"{op} снова в реестре"


@pytest.mark.parametrize("module", MODULES)
def test_no_operation_speaks_of_iptables_ipset_or_the_old_gates(module):
    """Приём правил iptables блокировок, наборы ipset транзита и ворота SSH до 4.2 — у шага S8
    переходного пакета; постоянный модуль о них не знает ни именем операции, ни аргументом."""
    for name, fn in contract.ops(module).items():
        words = [name, *contract.params(f"{module}.{name}")]
        assert not any(w in x for x in words for w in ("legacy", "iptables", "ipset", "gate", "adopt", "sweep")), \
            f"{module}.{name}: {words}"


def test_the_transit_state_has_no_fields_of_the_old_binding():
    fields = {f for cls in (RT.State, RT.SetState, RT.PolicyState) for f in typing.get_type_hints(cls)}
    assert not {f for f in fields if any(w in f for w in ("ipset", "legacy", "iptables", "mangle"))}, fields


def test_the_fw_contract_has_its_sixteen_operations():
    assert sorted(contract.ops("fw")) == sorted([
        "drop_put", "drop_get", "drop_live", "host_put", "host_state", "host_set",
        "host_accepted", "host_render", "acct_get", "acct_put", "gw_table",
        "gw_lan_table", "gw_forward", "gw_set_put", "gw_local", "gw_local_put"])


def test_the_gateway_dynamic_sets_carry_both_families_and_the_tunnel_list():
    assert set(typing.get_args(FW.GwDynSet)) == {"ssh_allow4", "ssh_allow6", "tunnel_ssh4", "server4", "lan4",
                                                  "lan6"}


def test_the_host_spec_carries_the_tunnel_rule_fields():
    hints = typing.get_type_hints(FW.HostSpec)
    assert {"tunnel_admin4", "tunnel_ssh4", "tunnel_ssh_ports", "tunnel_nets4"} <= set(hints)
    spec = FW.HostSpec(ssh_port=22)
    assert spec.tunnel_ssh4 == () and spec.tunnel_ssh_ports == ()
