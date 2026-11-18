"""`iface` по договору без исполнения: состав операций, вид и класс времени, секреты, классы
клиентов по реестру, сборка гостя.

Цена ошибки: операция над интерфейсом сервера, открытая терминалу или процессу открытия, —
пиры и адреса правятся мимо агента (сверка их не увидит, пользователи теряют VPN без следа);
чтение секрета без пометы — закрытый ключ интерфейса или общий ключ в журнале агента; срок,
длиннее класса времени, — клиент снимает вызов раньше, чем служба хоста ответила.
"""
from __future__ import annotations

import os

import pytest

from awgbot.core import guest

from tests5.kit.core import assembly, contract, outcome

OPS = sorted(contract.ops("iface"))

# сводная таблица операций области: вид · класс времени · секрет
TABLE = {
    "addr_del": ("act", "apply", False), "addr_put": ("act", "apply", False), "addrs": ("read", "read", False),
    "addrs_all": ("read", "read", False), "allowed": ("read", "read", False), "conf_peers": ("read", "read", False),
    "conf_wait": ("read", "apply", False), "define": ("act", "apply", False), "define_result": ("read", "read", False),
    "handshake": ("read", "apply", False), "heads": ("read", "read", False), "image": ("read", "apply", True),
    "live_addrs": ("read", "read", False), "names": ("read", "read", False), "params": ("read", "read", False),
    "peer_allowed_live": ("act", "apply", False), "peer_del": ("act", "apply", False),
    "peer_endpoint_live": ("act", "apply", False), "peer_put": ("act", "apply", False), "psk": ("read", "read", True),
    "rebuild": ("act", "apply", False), "restart": ("act", "script", False), "retire": ("act", "apply", False),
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


@pytest.mark.parametrize("op, cls", [(f"iface.{n}", c) for n in OPS for c in ("open", "cli")])
def test_a_closed_class_is_denied_before_anything_runs(core_system, core_as, op, cls):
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
def test_the_agent_reaches_the_executor(core_as, name):
    """Класс `agent` проходит диспетчер: ответ, предметный отказ или (пока тела нет) сбой
    исполнителя — но не отказ класса."""
    op = f"iface.{name}"
    try:
        got = core_as("agent").call(op, **contract.sample_args(op), within=30)
    except Exception as e:                          # noqa: BLE001 — нужен только не-классовый исход
        assert (getattr(e, "name", None), getattr(e, "data", {}).get("why")) != ("denied", "class"), e
    else:
        outcome.check_answer(op, got)


def test_the_guest_build_runs_the_peer_and_address_operations_and_rebuild():
    """В зоне — пиры, адреса, чтения конфига клона, слежение и `rebuild`; заведение,
    перезапуск, гашение интерфейса и образ для пакета — нет."""
    assert guest.GUEST_OPS["iface"] == {"show", "params", "conf_peers", "allowed", "addrs", "heads", "psk",
                                        "live_addrs", "peer_put", "peer_del", "rebuild", "peer_allowed_live",
                                        "addr_put", "addr_del", "conf_wait"}


def test_the_module_body_is_either_present_or_stood_in():
    assert assembly.present("iface") or "iface" in assembly.ABSENT
