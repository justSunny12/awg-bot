"""`unit.adapter_on` и итог `adapter_settle`: юнит, выключенный до включения по лежащему файлу, отказ итога
выключает снова, файл остаётся; включённый до него — итог не трогает.

Цена ошибки: бот, не назвавший себя на сохранённом токене, остаётся на автозагрузке и перезапускается без
конца, хотя установка сказала «не закончена»; отказ итога, стёрший файл, — сохранённый токен потерян.
"""
from __future__ import annotations

import pytest

from tests5.core.unit.test_core5_unit_adapter import CORE_CONF, ENV, TOKEN, TOKEN2, _put, _verbs
from tests5.kit.core import outcome
from tests5.kit.core.client import CoreCaller
from tests5.kit.core.fixtures import LazyCore

TOKEN3 = "555555555:DUMMY_DUMMY_DUMMY_DUMMY_CCCC"


def _lay(core_system, *, enabled: bool) -> None:
    core_system.install("systemctl")
    core_system.program("systemctl", args=["is-enabled"], code=0 if enabled else 1)
    core_system.dir(CORE_CONF, mode=0o700)
    core_system.file(ENV, f"BOT_TOKEN={TOKEN}\n", mode=0o600)


def test_a_refused_verdict_turns_a_unit_that_was_off_off_again_and_keeps_the_file(core_system, core_as):
    _lay(core_system, enabled=False)
    agent = core_as("agent")
    agent.call("unit.adapter_on", adapter="telegram")
    before = core_system.read(ENV)
    assert agent.call("unit.adapter_settle", adapter="telegram", accepted=False) == "off"
    tail = _verbs(core_system)[-2:]
    assert tail == ["stop", "disable"], tail
    assert core_system.read(ENV) == before, "отказ итога включения без смены тронул файл адаптера"
    assert not core_system.exists(f"{ENV}.off"), "отметка выключенного юнита пережила итог"
    assert agent.call("unit.adapter_settle", adapter="telegram", accepted=False) == "idle", "итог повторился"


@pytest.mark.parametrize("enabled, accepted", [(True, False), (True, True), (False, True)])
def test_a_unit_that_was_on_or_an_accepted_verdict_leaves_the_unit_alone(core_system, core_as, enabled, accepted):
    _lay(core_system, enabled=enabled)
    agent = core_as("agent")
    agent.call("unit.adapter_on", adapter="telegram")
    n = len(core_system.calls("systemctl"))
    got = agent.call("unit.adapter_settle", adapter="telegram", accepted=accepted)
    assert got == ("kept" if accepted and not enabled else "idle"), got
    assert len(core_system.calls("systemctl")) == n, "итог тронул юнит"


def test_a_token_change_after_the_enable_takes_its_own_verdict(core_system, core_as):
    from tests5.core.unit.test_core5_unit_adapter import TOKEN2, _put
    _lay(core_system, enabled=False)
    agent = core_as("agent")
    agent.call("unit.adapter_on", adapter="telegram")
    core_system.program("systemctl", args=["is-enabled"], code=0)   # включение прошло: юнит на автозагрузке
    _put(agent, TOKEN2)
    assert agent.call("unit.adapter_settle", adapter="telegram", accepted=False) == "restored"
    assert TOKEN in core_system.read(ENV).decode()


def _tail(core_system) -> list[str]:
    return [v for v in _verbs(core_system) if v != "is-enabled"][-2:]


def test_a_put_over_a_unit_that_was_off_refused_brings_the_previous_back_and_turns_the_unit_off(core_system,
                                                                                               core_as):
    _lay(core_system, enabled=False)
    agent = core_as("agent")
    assert _put(agent, TOKEN2).prev is True
    assert agent.call("unit.adapter_settle", adapter="telegram", accepted=False) == "off"
    env = core_system.read(ENV).decode()
    assert TOKEN in env and TOKEN2 not in env, "отказ итога не вернул прежний файл"
    assert _tail(core_system) == ["stop", "disable"], "юнит, выключенный до смены, остался на автозагрузке"
    assert not core_system.exists(f"{ENV}.off")


def test_a_put_over_a_put_waiting_for_its_verdict_keeps_that_the_unit_was_off(core_system, core_as):
    _lay(core_system, enabled=False)
    agent = core_as("agent")
    _put(agent, TOKEN2)
    core_system.program("systemctl", args=["is-enabled"], code=0)   # первая смена включила юнит
    _put(agent, TOKEN3)
    assert agent.call("unit.adapter_settle", adapter="telegram", accepted=False) == "off"
    assert TOKEN in core_system.read(ENV).decode() and _tail(core_system) == ["stop", "disable"]


def test_a_restart_of_the_host_service_before_the_verdict_keeps_that_the_unit_was_off(core_system, core_env,
                                                                                       core_as):
    _lay(core_system, enabled=False)
    core_as("agent").call("unit.adapter_on", adapter="telegram")
    again = LazyCore(core_env)                                     # служба хоста перезапущена: памяти прежней нет
    try:
        assert CoreCaller(again, "agent").call("unit.adapter_settle", adapter="telegram", accepted=False) == "off"
    finally:
        again.close()
    assert _tail(core_system) == ["stop", "disable"]
    assert TOKEN in core_system.read(ENV).decode()


@pytest.mark.parametrize("accepted_between", [True, False])
def test_a_working_unit_enabled_again_and_refused_is_left_on(core_system, core_as, accepted_between):
    _lay(core_system, enabled=False)
    agent = core_as("agent")
    agent.call("unit.adapter_on", adapter="telegram")
    if accepted_between:
        assert agent.call("unit.adapter_settle", adapter="telegram", accepted=True) == "kept"
    core_system.program("systemctl", args=["is-enabled"], code=0)   # юнит работает и на автозагрузке
    agent.call("unit.adapter_on", adapter="telegram")
    n = len(core_system.calls("systemctl"))
    assert agent.call("unit.adapter_settle", adapter="telegram", accepted=False) == "idle"
    assert len(core_system.calls("systemctl")) == n, "повторное включение рабочего юнита и отказ его выключили"


@pytest.mark.parametrize("enabled", [False, True])
def test_a_refused_restart_after_the_enable_turns_a_unit_that_was_off_off_again(core_system, core_as, enabled):
    _lay(core_system, enabled=enabled)
    core_system.program("systemctl", code=1, err="Failed to restart unit\n", has=["restart"])
    agent = core_as("agent")
    agent.hello()
    outcome.assert_refusal(agent.refused("unit.adapter_on", adapter="telegram"), "failed", "restart")
    tail = _tail(core_system)
    assert tail == (["enable", "restart"] if enabled else ["stop", "disable"]), tail
    assert not core_system.exists(f"{ENV}.off"), "отметка пережила отказ включения"


def test_a_verdict_repeated_after_an_accepted_enable_is_idle_and_leaves_the_unit_on(core_system, core_as):
    _lay(core_system, enabled=False)
    agent = core_as("agent")
    agent.call("unit.adapter_on", adapter="telegram")
    assert agent.call("unit.adapter_settle", adapter="telegram", accepted=True) == "kept"
    assert not core_system.exists(f"{ENV}.off"), "принятый итог оставил отметку выключенного юнита"
    n = len(core_system.calls("systemctl"))
    assert agent.call("unit.adapter_settle", adapter="telegram", accepted=False) == "idle"
    assert len(core_system.calls("systemctl")) == n, "повтор итога выключил принятый юнит"


def restart_breaks_the_mark(args, stdin, state):
    """`systemctl restart`, который отказывает, а отметку выключенного юнита подменяет каталогом: её уборка
    отказывает тоже."""
    import os
    os.remove(state)
    os.mkdir(state)
    return "", "Failed to restart unit\n", 1


def test_a_mark_that_cannot_be_removed_after_a_refused_enable_does_not_replace_the_refusal(core_system, core_as,
                                                                                          caplog):
    _lay(core_system, enabled=False)
    core_system.program("systemctl", has=["restart"],
                        handler="tests5.core.unit.test_core5_unit_adapter_on_verdict:restart_breaks_the_mark",
                        state=str(core_system.path(f"{ENV}.off")))
    agent = core_as("agent")
    agent.hello()
    outcome.assert_refusal(agent.refused("unit.adapter_on", adapter="telegram"), "failed", "restart")
    assert _tail(core_system) == ["stop", "disable"], "юнит, выключенный до шага, остался включённым"
