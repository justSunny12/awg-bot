"""`awg-bot reserve open` (awg-bot.sh, `cmd_reserve open`): так процесс открытия запускает
служба хоста — временным юнитом с окружением, которое составила она (env сервера процессу
закрыт: `AWG_BOT_ENV=/dev/null`); руками из терминала — с умолчаниями установки, как прежде.
Аргументы (`--input`, `--line`) уходят процессу как есть. Руками — хранилище гостя сначала
монтируется заново пустым (`--store-fresh` скрипта зоны), его отказ — открытия нет.

Цена ошибки: команда, перебившая окружение юнита умолчаниями, отдаёт процессу открытия —
коду, разбирающему данные второй стороны, — путь к env сервера (токен бота резерва).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.unit.test_reserve_fixes_shell import SCRIPT, _func

pytestmark = pytest.mark.unit


def _run(tmp_path: Path, env: dict[str, str], *args: str, zone_rc: int = 0) -> subprocess.CompletedProcess:
    """Ветка `open` с подставными интерпретатором и скриптом зоны: оба пишут строку в
    журнал `calls`; скрипт зоны отвечает кодом `zone_rc`."""
    inst = tmp_path / "inst"
    (inst / "venv" / "bin").mkdir(parents=True, exist_ok=True)
    (inst / "install").mkdir(parents=True, exist_ok=True)
    calls = tmp_path / "calls"
    python = inst / "venv" / "bin" / "python"
    python.write_text(f'#!/bin/sh\necho "python" >> "{calls}"\n'
                      'echo "env=$AWG_BOT_ENV conf=$AWG_BOT_CONF_DIR data=$AWG_BOT_DATA_DIR pwd=$PWD args=$*"\n',
                      encoding="utf-8")
    python.chmod(0o755)
    (inst / "install" / "reserve-zone-setup.sh").write_text(f'echo "zone $*" >> "{calls}"\nexit {zone_rc}\n',
                                                            encoding="utf-8")
    harness = "\n".join(["set -euo pipefail", f'INSTALL_DIR="{inst}"', 'DATA_DIR="/var/lib/x-data"',
                         'ENV_FILE="/etc/x/env" CONF_DIR="/etc/x/conf"', 'die() { echo "DIE: $*"; exit 1; }',
                         "require_root() { :; }", _func(SCRIPT, "cmd_reserve"), f"cmd_reserve open {' '.join(args)}"])
    clean = {k: v for k, v in env.items()}
    clean["PATH"] = "/usr/bin:/bin"
    return subprocess.run(["bash", "-c", harness], capture_output=True, text=True, env=clean)


def _calls(tmp_path: Path) -> list[str]:
    path = tmp_path / "calls"
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def _open(tmp_path: Path, env: dict[str, str], *args: str) -> str:
    r = _run(tmp_path, env, *args)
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


def test_a_manual_run_mounts_the_store_anew_before_the_process(tmp_path):
    """Руками (без входа от службы хоста) хранилище гостя — сначала заново пустым тем же
    режимом скрипта зоны, что у службы хоста: в нём могли остаться ссылки прежнего гостя."""
    _open(tmp_path, {})
    assert _calls(tmp_path) == ["zone --store-fresh", "python"], _calls(tmp_path)


def test_a_refused_fresh_store_starts_no_opening(tmp_path):
    r = _run(tmp_path, {}, zone_rc=1)
    assert r.returncode != 0
    assert _calls(tmp_path) == ["zone --store-fresh"], _calls(tmp_path)


def test_the_host_service_launch_does_not_remount_the_store(tmp_path):
    """Служба хоста уже смонтировала хранилище заново перед запуском юнита; второе
    монтирование стёрло бы то, что она положила."""
    _open(tmp_path, {"AWG_BOT_ENV": "/dev/null"}, "--input", "/run/awg-core/rsvopen/in-01.json")
    assert _calls(tmp_path) == ["python"], _calls(tmp_path)
