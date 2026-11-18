"""`unit` — юниты systemd из закрытого перечня: состояние, юнит подъёма интерфейса,
перезапуск юнитов частей.

Цена ошибки: юнит вне перечня, принятый к перезапуску, — агент перезапускает sshd или
файервол хоста; перезапуск своего же юнита с ожиданием — агент ждёт собственной остановки и
снимается по сроку, а перезапуск висит; «systemd не ответил», отданное отказом, — терминал при
остановленном агенте не может сказать человеку, что со службой.
"""
from __future__ import annotations

import typing

import pytest

from awgbot.core.unit import model as U

from tests5.kit.core import outcome

def _asked(system, core_as):
    """Сколько раз systemd уже спрашивали — после сборки службы хоста (её шаги старта не в счёт)."""
    core_as("agent").hello()
    return len(system.calls("systemctl"))


SHOW = "ActiveState=failed\nUnitFileState=enabled\nResult=exit-code\n"


@pytest.mark.parametrize("cls", ["agent", "cli"])
def test_state_reads_the_three_properties_of_the_unit(core_system, core_as, cls):
    core_system.program("systemctl", out=SHOW, has=["awg-agent.service"])
    got = core_as(cls).call("unit.state", name="awg-agent.service")
    assert (got.active, got.file_state, got.result) == ("failed", "enabled", "exit-code"), got


@pytest.mark.parametrize("silence", ["code", "missing"])
def test_state_without_an_answer_from_systemd_is_empty_not_a_refusal(core_system, core_as, silence):
    if silence == "code":
        core_system.program("systemctl", code=1, err="Failed to connect to bus: No such file or directory\n")
    else:
        core_system.uninstall("systemctl")
    got = core_as("agent").call("unit.state", name="awg-bot.service")
    assert (got.active, got.file_state, got.result) == ("", "", ""), got


@pytest.mark.parametrize("name", typing.get_args(U.UnitName))
def test_every_unit_of_the_list_can_be_asked(core_system, core_as, name):
    core_system.program("systemctl", out="ActiveState=active\nUnitFileState=enabled\nResult=success\n", has=[name])
    assert core_as("agent").call("unit.state", name=name).active == "active"
    assert any(name in c.args for c in core_system.calls("systemctl")), core_system.calls("systemctl")


@pytest.mark.parametrize("name", ["awg-core.service", "ssh.service", "sshd.service", "awg-quick@awg0.service",
                                  "awg-bot-guest.service"])
def test_a_unit_outside_the_list_is_refused_and_systemd_is_not_asked(core_system, core_as, name):
    core_system.install("systemctl")
    before = _asked(core_system, core_as)
    with pytest.raises(Exception) as e:
        core_as("agent").raw("unit.state", {"name": name})
    assert getattr(e.value, "name", None) == "invalid", e.value
    assert len(core_system.calls("systemctl")) == before


@pytest.mark.parametrize("cls", ["agent", "cli"])
def test_the_interface_unit_is_read_by_the_interface_name(core_system, core_as, cls):
    core_system.program("systemctl", out="ActiveState=active\nUnitFileState=enabled\nResult=success\n",
                        has=["awg-quick@awg0.service"])
    got = core_as(cls).call("unit.iface_state", iface="awg0")
    assert (got.active, got.file_state) == ("active", "enabled"), got


def test_the_interface_unit_of_a_name_off_the_shape_asks_nothing(core_system, core_as):
    core_system.install("systemctl")
    before = _asked(core_system, core_as)
    with pytest.raises(Exception) as e:
        core_as("agent").raw("unit.iface_state", {"iface": "awg0;reboot"})
    assert getattr(e.value, "name", None) == "invalid"
    assert len(core_system.calls("systemctl")) == before


# ── restart ──────────────────────────────────────────────────────────────────
def test_restart_of_the_bot_unit_runs_systemd_restart_of_that_unit(core_system, core_as):
    core_system.install("systemctl")
    assert core_as("agent").call("unit.restart", name="awg-bot.service") is None
    restarts = [c.args for c in core_system.calls("systemctl") if "restart" in c.args]
    assert restarts and all("awg-bot.service" in a for a in restarts), restarts


def test_the_callers_own_unit_is_restarted_without_waiting_for_its_stop(core_system, core_as):
    """Агент перезапускает свой юнит приказом в очередь: ответ приходит до остановки. Ждущий
    перезапуск здесь не вернулся бы вовсе."""
    core_system.program("systemctl", hang=True, has=["restart", "awg-agent.service"])
    core_system.program("systemctl", has=["restart", "awg-agent.service", "--no-block"])
    assert core_as("agent").call("unit.restart", name="awg-agent.service", within=30) is None


def test_a_refused_restart_is_failed_restart_with_the_text_of_systemd(core_system, core_as):
    core_system.program("systemctl", code=1, err="Job for awg-bot.service failed because the control process "
                                                 "exited with error code.\n", has=["restart"])
    err = core_as("agent").refused("unit.restart", name="awg-bot.service")
    outcome.assert_refusal(err, "failed", "restart")
    assert "control process" in str(err.data.get("detail", "")), err


@pytest.mark.parametrize("name", [n for n in typing.get_args(U.UnitName) if n not in typing.get_args(U.Restartable)])
def test_only_units_of_the_parts_are_restarted(core_system, core_as, name):
    core_system.install("systemctl")
    before = _asked(core_system, core_as)
    with pytest.raises(Exception) as e:
        core_as("agent").raw("unit.restart", {"name": name})
    assert getattr(e.value, "name", None) == "invalid", e.value
    assert len(core_system.calls("systemctl")) == before, f"перезапуск чужого юнита {name} дошёл до systemd"
