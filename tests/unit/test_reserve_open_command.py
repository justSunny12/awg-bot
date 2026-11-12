"""`awg-bot reserve open` (awg-bot.sh, `cmd_reserve open`): так процесс открытия запускает
служба хоста — временным юнитом с окружением, которое составила она (env сервера процессу
закрыт: `AWG_BOT_ENV=/dev/null`); руками из терминала — с умолчаниями установки, как прежде.
Аргументы (`--input`, `--line`) уходят процессу как есть.

Цена ошибки: команда, перебившая окружение юнита умолчаниями, отдаёт процессу открытия —
коду, разбирающему данные второй стороны, — путь к env сервера (токен бота резерва).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.unit.test_reserve_fixes_shell import SCRIPT, _func

pytestmark = pytest.mark.unit


def _open(tmp_path: Path, env: dict[str, str], *args: str) -> str:
    inst = tmp_path / "inst"
    (inst / "venv" / "bin").mkdir(parents=True, exist_ok=True)
    python = inst / "venv" / "bin" / "python"
    python.write_text('#!/bin/sh\necho "env=$AWG_BOT_ENV conf=$AWG_BOT_CONF_DIR data=$AWG_BOT_DATA_DIR pwd=$PWD args=$*"\n',
                      encoding="utf-8")
    python.chmod(0o755)
    harness = "\n".join(["set -euo pipefail", f'INSTALL_DIR="{inst}"', 'DATA_DIR="/var/lib/x-data"',
                         'ENV_FILE="/etc/x/env" CONF_DIR="/etc/x/conf"', 'die() { echo "DIE: $*"; exit 1; }',
                         "require_root() { :; }", _func(SCRIPT, "cmd_reserve"), f"cmd_reserve open {' '.join(args)}"])
    clean = {k: v for k, v in env.items()}
    clean["PATH"] = "/usr/bin:/bin"
    r = subprocess.run(["bash", "-c", harness], capture_output=True, text=True, env=clean)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.strip()


def test_the_environment_of_the_host_service_unit_is_kept(tmp_path):
    out = _open(tmp_path, {"AWG_BOT_ENV": "/dev/null", "AWG_BOT_CONF_DIR": "/etc/u/conf", "AWG_BOT_DATA_DIR": "/var/u"},
                "--input", "/run/awg-core/rsvopen/in-01.json", "--line", "/run/awg-core/rsvopen/in-01.line")
    assert out.startswith("env=/dev/null conf=/etc/u/conf data=/var/u "), out
    assert out.endswith("args=-m tools.rsvopen --input /run/awg-core/rsvopen/in-01.json "
                        "--line /run/awg-core/rsvopen/in-01.line"), out
    assert f"pwd={tmp_path / 'inst'}" in out


def test_a_manual_run_gets_the_install_defaults(tmp_path):
    out = _open(tmp_path, {})
    assert out.startswith("env=/etc/x/env conf=/etc/x/conf data=/var/lib/x-data "), out
    assert out.endswith("args=-m tools.rsvopen"), out
