"""Замок установки (fd 9) во время сопряжения: вторая половина обновления отпускает его перед `__join`
(install/lib/updguard.sh), инструменты терминала (`cli_tool` в awg-bot.sh) его не наследуют.

Проба — запись в fd 9 у дочернего процесса: открыт — замок держит и он.

Цена ошибки: сопряжение идёт минутами — пока его процесс держит замок, сторож обновления не может его взять и
считает обновление идущим.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import etc_globals, fake_cmd, flat, sh_func
from tests5.scripts.update.test_update_then_join import TOKEN, _fragment

pytestmark = pytest.mark.unit

# проба — в подоболочке: ошибка перенаправления у специальной встроенной (`:`, `exec`) завершает dash, а с ним и
# пробу кодом 2 вместо ответа «закрыт»; завершается только подоболочка
PROBE = 'if ( exec 3>&9 ) 2>/dev/null; then echo "FD9=open"; else echo "FD9=closed"; fi'


def _bash(prog: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=20,
                          env={"PATH": "/usr/bin:/bin", **(env or {})})


def _lock(tmp_path: Path) -> str:
    return f'set -euo pipefail\nexec 9>"{tmp_path / "update.lock"}"\n'


def test_the_probe_sees_an_inherited_lock(tmp_path):
    me = tmp_path / "child"
    fake_cmd(me, f"#!/bin/sh\n{PROBE}\n")
    r = _bash(_lock(tmp_path) + f'"{me}"\n')
    assert r.stdout.strip() == "FD9=open", r.stdout + r.stderr


def test_the_join_after_the_update_does_not_hold_the_lock(tmp_path):
    me = tmp_path / "awg-bot.sh"
    fake_cmd(me, f'#!/bin/sh\n{PROBE}\necho "TOK=${{AWG_JOIN_TOKEN-}}"\n')
    r = _bash(_lock(tmp_path) + f'SELF_PATH="{me}"\n' + _fragment(), env={"AWG_UPDATE_THEN_JOIN": TOKEN})
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["FD9=closed", f"TOK={TOKEN}"], r.stdout


def test_a_terminal_tool_does_not_hold_the_lock(tmp_path):
    inst = tmp_path / "opt"
    (inst / "venv" / "bin").mkdir(parents=True)
    py = inst / "venv" / "bin" / "python"
    py.write_text(f"#!/bin/sh\n{PROBE}\n", encoding="utf-8")
    py.chmod(0o755)
    prog = (_lock(tmp_path) + f'INSTALL_DIR="{inst}"; DATA_DIR="{tmp_path / "data"}"\n'
            + etc_globals(tmp_path, etc=tmp_path / "etc") + "\nrequire_root() { :; }\n"
            + sh_func(flat(), "cli_tool") + "\ncli_tool status --joined\n")
    r = _bash(prog)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "FD9=closed", r.stdout
