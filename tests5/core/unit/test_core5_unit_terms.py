"""`unit`: сроки перезапуска и адаптера — `systemctl`, не уложившийся в срок, — отказ `timeout`
(юнит ещё работает), файлы адаптера как есть, программа добита.

Сроки идут в масштабе `core_scaled(SYSTEMCTL_S)`: перезапуск с ожиданием — 90 с у хоста, здесь — секунды.

Цена ошибки: срок перезапуска, отданный как `failed{restart}`, — агент откатывает токен поверх
юнита, который ещё поднимается, и бот встаёт на прежнем токене после принятого нового;
файлы, возвращённые по сроку, — то же с другой стороны; зависший `systemctl`, оставленный
жить, — второй перезапуск ждёт первого.
"""
from __future__ import annotations

import os

import pytest

from awgbot.core.unit.adapter import SYSTEMCTL_S

from tests5.kit.core import contract, outcome
from tests5.kit.core.system import alive

TOKEN = "123456789:DUMMY_DUMMY_DUMMY_DUMMY_AAAA"
ENV = "/etc/awg-bot/core/bot.env"              # файл адаптера части бота — в каталоге настроек службы хоста


def _unit_cut(err):
    """Срез `systemctl` над юнитом — одной формой во всех местах службы хоста (как у `link.gw_reassert`)."""
    outcome.assert_refusal(err, "timeout", "unit", program="systemctl")
    assert isinstance(err.data.get("seconds"), int) and err.data["seconds"] > 0, err


def _killed(system):
    hung = [c for c in system.calls("systemctl") if not any(d["pid"] == c.pid for d in system.finished("systemctl"))]
    assert hung, "зависшего systemctl в журнале нет"
    assert not any(alive(c.pid) for c in hung), "systemctl, не уложившийся в срок, остался жить"


@pytest.mark.parametrize("unit, has", [("awg-bot.service", ["restart", "awg-bot.service"]),
                                       ("awg-agent.service", ["--no-block", "restart", "awg-agent.service"])])
def test_a_restart_that_outlives_its_term_is_timeout_not_failed(core_system, core_as, core_scaled, unit, has):
    core_scaled(SYSTEMCTL_S)
    core_system.install("systemctl")
    core_system.program("systemctl", hang=True, has=has)
    err = core_as("agent").refused("unit.restart", name=unit)
    _unit_cut(err)
    _killed(core_system)


def test_a_put_whose_restart_outlives_its_term_keeps_the_files_for_the_verdict(core_system, core_as, core_scaled):
    core_scaled(SYSTEMCTL_S)
    core_system.install("systemctl")
    core_system.program("systemctl", hang=True, has=["restart", "awg-bot.service"])
    fd = contract.scratch_fd((TOKEN + "\n").encode())
    try:
        err = core_as("agent").refused("unit.adapter_put", adapter="telegram", secret=fd)
    finally:
        os.close(fd)
    _unit_cut(err)
    assert TOKEN not in repr(err.data)
    assert TOKEN in core_system.read(ENV).decode(), "новый файл убран по сроку — юнит ещё поднимается на нём"
    _killed(core_system)
    core_system.program("systemctl", has=["restart", "awg-bot.service"])
    assert core_as("agent").call("unit.adapter_settle", adapter="telegram", accepted=False) == "off"
    assert not core_system.exists(ENV)


def test_an_off_whose_stop_outlives_its_term_keeps_the_file(core_system, core_as, core_scaled):
    core_scaled(SYSTEMCTL_S)
    core_system.install("systemctl")
    core_system.file(ENV, f"BOT_TOKEN={TOKEN}\n", 0o600)
    core_system.program("systemctl", hang=True, has=["stop", "awg-bot.service"])
    err = core_as("agent").refused("unit.adapter_off", adapter="telegram")
    _unit_cut(err)
    assert core_system.exists(ENV), "файл адаптера убран, хотя юнит не остановился"
    _killed(core_system)


def test_a_second_adapter_command_that_cannot_wait_out_the_first_is_busy(core_system, core_as, core_scaled):
    """Перезапуск юнита части бота держит замок адаптера долго; вторая команда ждёт его не дольше
    своего срока и отвечает `busy{lock}`, ничего не тронув, — а не исполняется после того, как
    клиент получил отказ срока и уже не знает исхода."""
    core_scaled(SYSTEMCTL_S)
    import threading
    core_system.install("systemctl")
    core_system.program("systemctl", gate="restart", has=["restart", "awg-bot.service"])
    agent = core_as("agent")
    agent.hello()
    fd = contract.scratch_fd((TOKEN + "\n").encode())
    first = threading.Thread(target=lambda: _quiet(agent, fd), daemon=True)
    try:
        first.start()
        core_system.wait_started("systemctl", 2)            # включение, затем перезапуск, который держит замок
        stops = len([c for c in core_system.calls("systemctl") if "stop" in c.args])
        err = core_as("agent").refused("unit.adapter_off", adapter="telegram")
        assert (err.name, err.data.get("why")) == ("busy", "lock"), err
        assert len([c for c in core_system.calls("systemctl") if "stop" in c.args]) == stops, \
            "вторая команда тронула юнит, не дождавшись замка"
        assert core_system.exists(ENV)
    finally:
        core_system.open_gate("restart")
        first.join(30)
        os.close(fd)


def _quiet(agent, fd):
    try:
        agent.call("unit.adapter_put", adapter="telegram", secret=fd)
    except Exception:                                       # noqa: BLE001 — исход первой команды тест не сверяет
        pass
