"""`unit`: сроки перезапуска и адаптера — `systemctl`, не уложившийся в срок, — отказ `timeout`
(юнит ещё работает), файлы адаптера как есть, программа добита.

Сроки идут в масштабе `core_fast`: перезапуск с ожиданием — 90 с у хоста, здесь — секунды.

Цена ошибки: срок перезапуска, отданный как `failed{restart}`, — агент откатывает токен поверх
юнита, который ещё поднимается, и бот встаёт на прежнем токене после принятого нового;
файлы, возвращённые по сроку, — то же с другой стороны; зависший `systemctl`, оставленный
жить, — второй перезапуск ждёт первого.
"""
from __future__ import annotations

import os

import pytest

from tests5.kit.core import contract
from tests5.kit.core.system import BOT_CONF, alive

TOKEN = "123456789:DUMMY_DUMMY_DUMMY_DUMMY_AAAA"
ENV = f"{BOT_CONF}/bot.env"


def _killed(system):
    hung = [c for c in system.calls("systemctl") if not any(d["pid"] == c.pid for d in system.finished("systemctl"))]
    assert hung, "зависшего systemctl в журнале нет"
    assert not any(alive(c.pid) for c in hung), "systemctl, не уложившийся в срок, остался жить"


@pytest.mark.parametrize("unit, has", [("awg-bot.service", ["restart", "awg-bot.service"]),
                                       ("awg-agent.service", ["--no-block", "restart", "awg-agent.service"])])
def test_a_restart_that_outlives_its_term_is_timeout_not_failed(core_system, core_as, core_fast, unit, has):
    core_system.install("systemctl")
    core_system.program("systemctl", hang=True, has=has)
    err = core_as("agent").refused("unit.restart", name=unit)
    assert err.name == "timeout", err
    _killed(core_system)


def test_a_put_whose_restart_outlives_its_term_keeps_the_files_for_the_verdict(core_system, core_as, core_fast):
    core_system.install("systemctl")
    core_system.program("systemctl", hang=True, has=["restart", "awg-bot.service"])
    fd = contract.scratch_fd((TOKEN + "\n").encode())
    try:
        err = core_as("agent").refused("unit.adapter_put", adapter="telegram", secret=fd)
    finally:
        os.close(fd)
    assert err.name == "timeout", err
    assert TOKEN not in repr(err.data)
    assert TOKEN in core_system.read(ENV).decode(), "новый файл убран по сроку — юнит ещё поднимается на нём"
    _killed(core_system)
    core_system.program("systemctl", has=["restart", "awg-bot.service"])
    assert core_as("agent").call("unit.adapter_settle", adapter="telegram", accepted=False) == "off"
    assert not core_system.exists(ENV)


def test_an_off_whose_stop_outlives_its_term_keeps_the_file(core_system, core_as, core_fast):
    core_system.install("systemctl")
    core_system.file(ENV, f"BOT_TOKEN={TOKEN}\n", 0o600)
    core_system.program("systemctl", hang=True, has=["stop", "awg-bot.service"])
    err = core_as("agent").refused("unit.adapter_off", adapter="telegram")
    assert err.name == "timeout", err
    assert core_system.exists(ENV), "файл адаптера убран, хотя юнит не остановился"
    _killed(core_system)
