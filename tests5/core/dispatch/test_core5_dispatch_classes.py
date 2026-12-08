"""Диспетчер службы хоста: класс клиента решает до исполнителя.

Каждая операция договора, вызванная классом, которому она не открыта, — отказ
`denied{why: class}`, и на хосте ничего не происходит: ни программы, ни записи. Классы вне
перечня службы хоста (`guest`, `bot`) не получают ничего. Открытое классу — доходит до
исполнителя.

Цена ошибки: служба хоста — единственная часть с правами root. Операция, дошедшая до
исполнителя от чужого класса, — команда root из терминала мимо агента.
"""
from __future__ import annotations

import importlib
import os

import pytest

from tests5.kit.core import contract, outcome
from tests5.kit.core.client import CoreCaller

def _role(op: str) -> str:
    """Роль хоста, у службы хоста которой операция есть (у обеих — сервер)."""
    module, _, name = op.partition(".")
    return "server" if name in importlib.import_module(f"awgbot.core.{module}.api").SERVED["server"] else "gateway"


CLOSED = [(op, cls) for op in contract.all_ops() for cls in contract.closed_to(op)]


def _fd_factory(opened):
    def fd():
        opened.append(contract.scratch_fd())
        return opened[-1]
    return fd


def _untouched(system):
    """Снимок того, что тело вправе было бы тронуть: журнал программ и файлы корня."""
    return len(system.calls()), system.tree("/")


@pytest.mark.parametrize("op, cls", CLOSED, ids=[f"{op}-{cls}" for op, cls in CLOSED])
def test_an_operation_closed_to_the_class_is_denied_and_touches_nothing(core_system, core_as, request, op, cls):
    if _role(op) == "gateway":
        request.getfixturevalue("core_gateway")
    opened: list[int] = []
    try:
        args = contract.sample_args(op, fd=_fd_factory(opened))
        caller = core_as(cls)
        caller.hello()
        before = _untouched(core_system)
        err = caller.refused(op, **args)
    finally:
        for fd in opened:
            os.close(fd)
    outcome.assert_refusal(err, "denied", "class")
    assert _untouched(core_system) == before, f"{op} от класса {cls} тронул хост"


@pytest.mark.parametrize("op", sorted(op for op in contract.all_ops(("unit", "job")) if "cli" in contract.clients(op)))
def test_reads_open_to_the_terminal_reach_the_executor(core_system, core_as, op):
    """Терминал при остановленном агенте узнаёт состояние юнитов и идущие задания."""
    core_system.program("systemctl", out="ActiveState=inactive\nUnitFileState=enabled\nResult=success\n")
    got = core_as("cli").call(op, **contract.sample_args(op))
    outcome.check_answer(op, got)



@pytest.mark.parametrize("cls", ["guest", "bot", "root"])
def test_a_class_outside_the_host_service_gets_nothing(core_system, core_dispatcher, cls):
    """Класса `guest` у службы хоста больше нет, бот к ней не подключается: ни одна операция
    не исполняется."""
    before = _untouched(core_system)
    caller = CoreCaller(core_dispatcher, cls, greet=False)
    for op in ("host.boot", "unit.state", "job.running"):
        with pytest.raises(Exception) as e:
            caller.call(op, **contract.sample_args(op))
        assert getattr(e.value, "name", None) in ("denied", "unknown_op"), e.value
    assert _untouched(core_system) == before


@pytest.mark.parametrize("cls", contract.CLASSES)
def test_a_class_greets_only_as_its_own_part(core_dispatcher, cls):
    for part in contract.CLASSES:
        caller = CoreCaller(core_dispatcher, cls, part=part, greet=False)
        if part == cls:
            caller.hello()
            continue
        with pytest.raises(Exception) as e:
            caller.hello()
        assert getattr(e.value, "name", None) == "denied", f"класс {cls} назвался частью {part}: {e.value!r}"
        outcome.assert_refusal(e.value, "denied", "part")


@pytest.mark.parametrize("actor", ["telegram:123", "cli:root", "system:core"])
def test_an_actor_in_a_host_service_call_is_denied(core_system, core_as, actor):
    """Акторов служба хоста не принимает: кто стоит за командой, знает агент."""
    caller = core_as("agent")
    caller.hello()
    before = _untouched(core_system)
    with pytest.raises(Exception) as e:
        caller.call("unit.state", name="awg-agent.service", actor=actor)
    assert getattr(e.value, "name", None) == "denied", e.value
    outcome.assert_refusal(e.value, "denied", "actor")
    assert _untouched(core_system) == before


@pytest.mark.parametrize("cls", ["cli"])
def test_a_descriptor_sent_with_a_closed_operation_reaches_nothing_and_is_closed(core_system, core_as, cls):
    """Операцию видит каждый класс, а пускает — её класс: дескриптор, присланный к закрытой
    классу операции, до исполнителя не доходит."""
    caller = core_as(cls)
    caller.hello()
    fd = contract.scratch_fd(b"123456789:DUMMY_DUMMY_DUMMY_DUMMY_AAAA\n")
    try:
        err = caller.refused("unit.adapter_put", adapter="telegram", secret=fd)
    finally:
        os.close(fd)
    outcome.assert_refusal(err, "denied", "class")
    assert core_system.calls() == [] and not core_system.exists("/etc/awg-bot/bot/bot.env")
