"""`iface` по договору без исполнения: состав операций, вид и класс времени, секреты, классы
клиентов по реестру.

Цена ошибки: операция над интерфейсом сервера, открытая терминалу, —
пиры и адреса правятся мимо агента (сверка их не увидит, пользователи теряют VPN без следа);
чтение секрета без пометы — закрытый ключ интерфейса или общий ключ в журнале агента; срок,
длиннее класса времени, — клиент снимает вызов раньше, чем служба хоста ответила.
"""
from __future__ import annotations


import os

import pytest


from tests5.kit.core import contract, outcome

OPS = sorted(contract.ops("iface"))

# сводная таблица операций области: вид · класс времени · секрет
TABLE = {
    "addrs": ("read", "read", False),
    "addrs_all": ("read", "read", False), "allowed": ("read", "read", False), "conf_peers": ("read", "read", False),
    "conf_wait": ("read", "apply", False), "define": ("act", "apply", False), "define_result": ("read", "read", False),
    "handshake": ("read", "apply", False), "handshakes": ("read", "read", False), "heads": ("read", "read", False),
    "live_addrs": ("read", "read", False), "names": ("read", "read", False), "params": ("read", "read", False),
    "peer_del": ("act", "apply", False),
    "peer_endpoint_live": ("act", "apply", False), "peer_put": ("act", "apply", False),
    "peer_renew": ("act", "apply", False), "psk": ("read", "read", True),
    "rebind": ("act", "apply", False), "rebuild": ("act", "apply", False), "restart": ("act", "script", False), "retire": ("act", "apply", False),
    "show": ("read", "read", False),
}


def test_the_module_has_exactly_the_operations_of_the_table():
    """`open_text` и `postup_drop` сняты: текста конфига агент не получает, строки вне модели
    снимает пересборка."""
    assert set(OPS) == set(TABLE), sorted(set(OPS) ^ set(TABLE))
    assert not {"open_text", "postup_drop"} & set(OPS)


@pytest.mark.parametrize("name", OPS)
def test_kind_time_class_and_secret_are_those_of_the_table(name):
    op = f"iface.{name}"
    assert (contract.kind(op), contract.time_class(op), contract.secret(op)) == TABLE[name], op


@pytest.mark.parametrize("name", OPS)
def test_every_operation_is_open_to_the_agent_only(name):
    assert contract.clients(f"iface.{name}") == {"agent"}


@pytest.mark.parametrize("op, cls", [(f"iface.{n}", c) for n in OPS for c in ("cli",)])
def test_a_closed_class_is_denied_before_anything_runs(request, core_system, core_as, op, cls):
    if contract.role_of(op) == "gateway":
        request.getfixturevalue("core_gateway")
    opened: list[int] = []

    def fd():
        opened.append(contract.scratch_fd())
        return opened[-1]
    try:
        caller = core_as(cls)
        caller.hello()
        err = caller.refused(op, **contract.sample_args(op, fd=fd))
    finally:
        for f in opened:
            os.close(f)
    outcome.assert_refusal(err, "denied", "class")
    assert core_system.calls() == [], f"{op} от {cls} запустил программы"


@pytest.mark.parametrize("name", OPS)
def test_the_agent_reaches_the_executor(core_as, request, name):
    """Класс `agent` проходит диспетчер службы хоста роли операции: ответ, предметный отказ или (пока
    тела нет) сбой исполнителя — но не отказ класса и не «операции нет»."""
    op = f"iface.{name}"
    if contract.role_of(op) == "gateway":
        request.getfixturevalue("core_gateway")
    try:
        got = core_as("agent").call(op, **contract.sample_args(op), within=30)
    except Exception as e:                          # noqa: BLE001 — нужен только не-классовый исход
        assert getattr(e, "name", None) is not None, f"не отказ провода, а сбой стенда: {e!r}"
        assert (getattr(e, "name", None), getattr(e, "data", {}).get("why")) != ("denied", "class"), e
        assert getattr(e, "name", None) != "unknown_op", f"{op}: операции нет у службы хоста своей роли — {e}"
    else:
        outcome.check_answer(op, got)
