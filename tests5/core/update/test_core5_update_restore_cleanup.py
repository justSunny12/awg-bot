"""Временный юнит восстановления по выходе (`ExecStopPost=`, при любом исходе сценария, и после KILL) сначала
доводит прерванное по журналу замены (`awg-bot restore --settle`, отказ его не мешает уборке), затем убирает
каталог копии в `/tmp`: сценарий, убитый до своей ловушки, иначе оставил бы хост наполовину заменённым и
расшифровываемую копию с одноразовым ключом в плане. Срок останова — явный: на ловушку и возврат; имя юнита —
в его окружении (по нему итог узнаёт ход в терминале)."""
from __future__ import annotations

import os

import pytest

from tests5.core.update import _make as mk

pytestmark = pytest.mark.unit


@pytest.fixture()
def host(core_system, core_env):
    mk.installer(core_system)
    mk.delivery(core_system, core_env)
    return core_system


def test_the_restore_unit_removes_its_copy_directory_on_any_exit(host, core_as):
    core_as("agent").call("update.restore", copy=mk.backup(host))
    [unit] = mk.spawns(host)
    staged = host.logical(mk.command(host, unit)[2])
    work = os.path.dirname(staged)
    post = [a for a in unit.args if a.startswith("--property=ExecStopPost=")]
    assert len(post) == 2, unit.args
    settle = post[0].split("=", 2)[2].split()
    assert settle[0].startswith("-") and settle[1:] == ["restore", "--settle"], settle
    assert host.logical(settle[0][1:]) == mk.INSTALLER, settle
    words = post[1].split("=", 2)[2].split()
    assert words[:3] == ["/bin/rm", "-rf", "--"] and host.logical(words[3]) == work, words
    assert os.path.basename(work).startswith("awg-core-restore-")
    [stop] = [a for a in unit.args if a.startswith("--property=TimeoutStopSec=")]
    assert int(stop.split("=", 2)[2]) >= 600, stop
    [name] = [a.split("=", 1)[1] for a in unit.args if a.startswith("--unit=")]
    assert f"--setenv=AWG_RESTORE_UNIT={name}" in unit.args, unit.args
