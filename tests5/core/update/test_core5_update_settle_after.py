"""Юниты установки и отката набора по выходе при любом исходе зовут `awg-bot __update_settle` (`ExecStopPost=`,
отказ входа юниту не в счёт): установщик, убитый посреди дела без перезагрузки, иначе оставлял план возврата и
стоящие службы — шлюз молчал, пока к нему не придут. Фиксация и отметка жизни службы не останавливают — им не нужно;
у восстановления своя доводка (`restore --settle`)."""
from __future__ import annotations

import pytest

from tests5.core.update import _make as mk
from tests5.core.update.test_core5_update_apply import HOLD, _apply

pytestmark = pytest.mark.unit


@pytest.fixture()
def host(core_system, core_env):
    mk.installer(core_system)
    mk.delivery(core_system, core_env)
    return core_system


def _posts(host, unit) -> list[list[str]]:
    return [a.split("=", 2)[2].split() for a in unit.args if a.startswith("--property=ExecStopPost=")]


def _apply_unit(host, agent):
    data = mk.archive()
    _apply(agent, data, mk.sign(data), hold=HOLD)
    [unit] = mk.spawns(host)
    return unit


def _revert_unit(host, agent):
    host.program("awg-bot", hang=True, install=False)
    agent.call("update.revert", to="5.0.1")
    [unit] = mk.spawns(host)
    return unit


@pytest.mark.parametrize("make", [_apply_unit, _revert_unit], ids=["apply", "revert"])
def test_the_unit_that_stops_the_services_settles_the_host_on_any_exit(host, core_as, make):
    unit = make(host, core_as("agent"))
    [post] = _posts(host, unit)
    assert post[0].startswith("-") and host.logical(post[0][1:]) == mk.INSTALLER, post
    assert post[1:] == ["__update_settle"], post
    # команда самого юнита — после свойств: systemd-run читает свойства до неё
    assert unit.args.index(next(a for a in unit.args if a.startswith("--property=ExecStopPost="))) \
        < next(i for i, a in enumerate(unit.args) if host.logical(a) == mk.INSTALLER), unit.args


@pytest.mark.parametrize("op", ["alive", "commit"])
def test_the_units_that_stop_nothing_have_no_settle(host, core_as, op):
    host.program("awg-bot", hang=True, install=False)
    core_as("agent").call(f"update.{op}")
    [unit] = mk.spawns(host)
    assert _posts(host, unit) == [], unit.args
