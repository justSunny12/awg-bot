"""Сторож обновления, когда замок установки держит другое действие, и повторное взятие своего замка.

Таймер сторожа разовый: отработав и не взяв замок за срок (его держит долгая первая половина другого
обновления или восстановление из копии), сторож без перевзвода оставил бы новую версию, так и не вышедшую
на связь, без отката до перезапуска службы хоста. Занятость замка подставляет `flock`, который отказывает
сразу (как по истечении срока). Обвязка — tests5/scripts/update/test_update_guard.py.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import flat, sh_func
from tests5.scripts.update.test_update_guard import _exe, _Host

pytestmark = pytest.mark.unit


def _busy(tmp_path: Path) -> _Host:
    """Обновление прошло вторую половину, сторож взведён; теперь замок занят чужим действием."""
    host = _Host(tmp_path)
    host.post_update()
    assert (host.rootdir / "update-guard").exists()
    _exe(host.bin / "flock", '#!/bin/sh\necho "flock $*" >> "$CALLS"\nexit 1\n')
    return host


def test_the_timer_guard_that_misses_the_lock_rearms_itself_for_a_minute(tmp_path):
    host = _busy(tmp_path)
    host.guard()
    log = host.log()
    assert any(c.startswith("flock -w 120") for c in log), log
    run = [c for c in log if c.startswith("systemd-run")]
    assert len(run) == 1, f"сторож, не взявший замок, не перевзведён ровно один раз: {log}"
    assert "--on-active=1min" in run[0] and run[0].endswith("__update_guard"), run[0]
    assert (host.rootdir / "update-guard").exists(), "сторож снят, ничего не решив"
    assert host.whose() == "new", "без замка тронут код"
    assert not [c for c in log if c.startswith("systemctl stop")], log


@pytest.mark.parametrize("mode", ["--alive", "--start"])
def test_the_bot_and_service_start_do_not_rearm_on_a_busy_lock(tmp_path, mode):
    """Бот после отметки жизни и старт службы хоста таймером не владеют: у них таймер сторожа свой и жив,
    второй взвод под тем же именем был бы лишним (или отказом systemd-run)."""
    host = _busy(tmp_path)
    host.mark(host.new)
    host.guard(mode)
    log = host.log()
    assert any(c.startswith("flock") for c in log), log
    assert not [c for c in log if c.startswith("systemd-run")], log
    assert (host.rootdir / "update-guard").exists() and host.whose() == "new"


@pytest.mark.skipif(shutil.which("flock") is None, reason="нет flock")
def test_taking_the_own_lock_a_second_time_does_not_let_it_go(tmp_path):
    """Доводка на старте службы хоста и откат набора берут замок повторно в том же процессе. Новое открытие
    fd 9 закрыло бы прежнее и на миг отпустило замок — ждущий сторож или фиксация вошли бы посреди чужого
    хода. Видно по первому файлу замка: после второго взятия (путь уже другой) он всё ещё занят."""
    first, other = tmp_path / "first.lock", tmp_path / "other.lock"
    prog = "\n".join([
        "set -euo pipefail", f'UPDATE_ROOT_DIR="{tmp_path / "state"}"; UPDATE_RUNNING="$UPDATE_ROOT_DIR/update-running"',
        f'UPDATE_LOCK="{first}"', "UPDATE_LOCK_MINE=0", sh_func(flat(), "update_lock"),
        "update_lock -n || { echo FIRST-REFUSED; exit 1; }",
        f'UPDATE_LOCK="{other}"',
        "update_lock -w 5 || { echo SECOND-REFUSED; exit 1; }",
        f'if flock -n "{first}" true; then echo FREE; else echo HELD; fi',
        'cat "$UPDATE_RUNNING"; echo "$$"'])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"})
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout.split()
    assert out[0] == "HELD", f"второе взятие своего замка его отпустило: {r.stdout}"
    assert out[1] == out[2], "в update-running не pid держателя"
