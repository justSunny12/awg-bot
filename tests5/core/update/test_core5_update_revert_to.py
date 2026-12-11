"""Возврат на названную версию и служебный вход обновления: `revert(to)` и `revert_ready(to)` несут `--to <версия>`
установщику (без неё — прежние слова), версия не по форме — отказ до юнита; установка идёт служебным входом
`__update`, а не глаголом человека.

Цена ошибки: шлюз, которого сервер ведёт назад, получает возврат без версии — установщик не найдёт источника
«снимок не новее цели» и откажет; значение вида «--check» вместо версии превращает возврат в проверку; служба хоста
зовёт `update`, который у шлюза — отказ по роли, и ни одно обновление шлюза не проходит.
"""
from __future__ import annotations

import pytest

from tests5.core.update import _make as mk
from tests5.kit.core import outcome


@pytest.fixture()
def host(core_system, core_env):
    mk.installer(core_system)
    mk.delivery(core_system, core_env)
    return core_system


def test_a_revert_to_a_version_names_it_to_the_installer(host, core_as):
    host.program("awg-bot", hang=True, install=False)
    assert core_as("agent").call("update.revert", to="5.0.1") is None
    [unit] = mk.spawns(host)
    assert mk.command(host, unit) == ("__update_revert", "--to", "5.0.1"), unit.argv


def test_a_revert_check_to_a_version_names_it_before_the_check(host, core_as):
    host.program("awg-bot", code=0, install=False)
    assert core_as("agent").call("update.revert_ready", to="5.0.1.2") is True
    [run] = host.calls("awg-bot")
    assert run.args == ("__update_revert", "--to", "5.0.1.2", "--check"), run.argv


@pytest.mark.parametrize("op", ["update.revert", "update.revert_ready"])
@pytest.mark.parametrize("bad", ["--check", "v5.0.1", "5.0", "5.0.1 x"])
def test_a_version_out_of_form_is_refused_before_any_program(host, core_as, op, bad):
    host.program("awg-bot", code=0, install=False)
    err = core_as("agent").refused(op, to=bad)
    outcome.assert_refusal(err, "invalid", "shape")
    assert mk.spawns(host) == [] and host.calls("awg-bot") == []
