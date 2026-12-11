"""Юнит загрузки таблицы защиты сервера в откате (install/lib/prevhost.sh `prev_units_put`, `prev_units_save`;
перечень — `prev_data_units` в install/lib/rollback.sh): он едет с юнитами частей — копия рядом с прежним кодом
и снимок его берут, возврат на версию, у которой его не было, снимает его с автозагрузки и убирает.

Цена ошибки: юнит, переживший откат на версию без него, грузил бы при старте системы файл таблицы рядом с
тем, как его грузит прежняя версия, а снятие установки той версии о нём не знает — он остался бы навсегда.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_globals, core_value, flat, sh_func

pytestmark = pytest.mark.unit

SRC = flat()
UNIT = "awg-bot-guard.service"


def _run(tmp: Path, call: str, *, start: int = 0) -> tuple[subprocess.CompletedProcess, list[str]]:
    log = tmp / "systemctl.log"
    prog = "\n".join([
        "set -euo pipefail", core_globals(tmp), f'UNIT_PATH="{tmp}/awg-bot.service"',
        f'systemctl() {{ echo "systemctl $*" >> "{log}"; return 0; }}',
        'log() { echo "LOG $*"; }; warn() { echo "WARN $*"; }',
        'PREV_UNITS=".prev-units"; UNITS_CHANGED=0', f"IN_CORE_START={start}",
        *(sh_func(SRC, n) for n in ("prev_data_units", "prev_units_put", "prev_units_save")), call])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stdout + r.stderr
    return r, (log.read_text(encoding="utf-8").splitlines() if log.exists() else [])


def _guard(tmp: Path) -> Path:
    return tmp / core_value("GUARD_UNIT_PATH").lstrip("/")


def _parts(tmp: Path) -> list[Path]:
    return [tmp / "awg-bot.service", *(tmp / core_value(n).lstrip("/")
                                        for n in ("CORE_UNIT_PATH", "AGENT_UNIT_PATH", "TARGET_PATH"))]


def _host(tmp: Path) -> Path:
    """Юниты частей и юнит таблицы стоят; копия прежней версии — юниты частей без него."""
    core_globals(tmp)                               # каталоги путей юнитов
    for p in [*_parts(tmp), _guard(tmp)]:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"# DUMMY {p.name}\n", encoding="utf-8")
    copy = tmp / "copy"
    copy.mkdir()
    for p in _parts(tmp):
        (copy / p.name).write_text(f"# DUMMY {p.name}\n", encoding="utf-8")
    return copy


def test_the_return_to_a_version_without_the_unit_takes_it_off(tmp_path):
    copy = _host(tmp_path)
    _, calls = _run(tmp_path, f'prev_units_put "{copy}"')
    assert f"systemctl disable {UNIT}" in calls, calls
    assert not _guard(tmp_path).exists()
    assert all(p.exists() for p in _parts(tmp_path))


def test_from_the_host_service_start_the_unit_goes_too(tmp_path):
    """Файл оставляется только юниту самой службы хоста: оставленный файл таблицы следующее обновление взяло бы
    за юнит прежней версии."""
    copy = _host(tmp_path)
    _, calls = _run(tmp_path, f'prev_units_put "{copy}"', start=1)
    assert f"systemctl disable {UNIT}" in calls, calls
    assert not _guard(tmp_path).exists()


def test_the_return_to_a_version_with_the_unit_puts_its_text_back(tmp_path):
    copy = _host(tmp_path)
    (copy / UNIT).write_text("# DUMMY previous text\n", encoding="utf-8")
    _, calls = _run(tmp_path, f'prev_units_put "{copy}"')
    assert _guard(tmp_path).read_text(encoding="utf-8") == "# DUMMY previous text\n"
    assert f"systemctl disable {UNIT}" not in calls


def test_the_copy_next_to_the_previous_code_takes_the_unit(tmp_path):
    _host(tmp_path)
    code = tmp_path / "code"
    code.mkdir()
    _run(tmp_path, f'prev_units_save "{code}"')
    assert (code / ".prev-units" / UNIT).read_text(encoding="utf-8") == f"# DUMMY {UNIT}\n"
