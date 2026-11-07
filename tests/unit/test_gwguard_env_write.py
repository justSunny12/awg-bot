"""
Файервол шлюза — запись firewall.env.

Файл пишет core (`fw.gw_env_put`, `core/fw/gw/env.py`) записью хоста.
Стережём: сбой записи (ENOSPC, обрыв) не оставляет временного файла рядом с
firewall.env (раньше .firewall.env.* копились в /etc/awg-gw при каждом
сбое) и не трогает прежний файл; права итога — 0644, как и были; фасад
агента пишет туда же, куда смотрит юнит обвязки.
"""
from __future__ import annotations

import os
import stat

import pytest

from awgbot.core.fw.gw.env import FW_ENV, GwEnv
from awgbot.core.fw.model import EnvLine
from awgbot.core.os.host import LinuxHost
from awgbot.proto.errors import ApiError
from awgbot.infra import gwguard

pytestmark = pytest.mark.unit


@pytest.fixture()
def env(tmp_path):
    """Тот же модуль core над настоящим диском: файл во временном каталоге."""
    p = tmp_path / "awg-gw" / "firewall.env"
    return p, GwEnv(LinuxHost(), path=str(p))


def test_a_failed_write_leaves_no_tmp_and_the_old_file(env, monkeypatch):
    p, mod = env
    mod.put((EnvLine("SSH_PORT", "2222"),))
    old = p.read_text()

    def boom(fd):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(os, "fsync", boom)
    with pytest.raises(ApiError) as ei:                 # сбой записи — отказ `failed {why: write}`, не трасса исполнителя
        mod.put((EnvLine("SSH_PORT", "2223"),))
    assert (ei.value.name, ei.value.data.get("why")) == ("failed", "write")
    monkeypatch.undo()
    assert p.read_text() == old
    assert [x.name for x in p.parent.iterdir()] == ["firewall.env"]


def test_the_env_stays_world_readable(env):
    p, mod = env
    mod.put((EnvLine("SSH_PORT", "2222"),))
    assert stat.S_IMODE(p.stat().st_mode) == 0o644
    assert 'SSH_PORT="2222"' in p.read_text()


def test_the_agent_writes_the_file_the_unit_reads_world_readable(core_inproc):
    """Фасад агента пишет тот же файл, что читают `EnvironmentFile` юнита и
    скрипт обвязки, с прежними правами 0644: иначе агент и обвязка видели бы
    разные настройки SSH."""
    gwguard.write_env(SSH_PORT="2222")
    f = core_inproc.host.files[FW_ENV]
    assert FW_ENV == "/etc/awg-gw/firewall.env" and f.mode == 0o644
    assert 'SSH_PORT="2222"' in f.data.decode()
