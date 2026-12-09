"""Установщик ставит пакеты, дождавшись замка dpkg: `ensure_ping` (пинг до шлюза) и
`ensure_python` (Python 3.12 из штатных репозиториев).

Цена ошибки: на свежем хосте замок первые минуты держат плановые обновления системы — вызов
без ожидания отказывает сразу, и пинг до шлюза остаётся без программы, а установка — без Python.
Проверяется прогоном функций с подставным `apt-get`, пишущим свои аргументы.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import flat
from tests5.scripts._parts import _func

pytestmark = pytest.mark.unit
LOCK = "-o DPkg::Lock::Timeout=120"


def _run(tmp_path: Path, body: str) -> tuple[subprocess.CompletedProcess, list[str]]:
    log, bin_dir = tmp_path / "calls.log", tmp_path / "bin"
    bin_dir.mkdir()
    apt = bin_dir / "apt-get"
    apt.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\nexit 0\n', encoding="utf-8")
    apt.chmod(0o755)
    prog = "\n".join(["set -euo pipefail", 'die() { echo "DIE $*" >&2; exit 1; }',
                      "log() { :; }; warn() { :; }", body])
    r = subprocess.run(["/bin/bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": str(bin_dir)})
    return r, log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def test_the_ping_package_waits_for_the_dpkg_lock(tmp_path):
    r, calls = _run(tmp_path, _func(flat(), "ensure_ping") + "\nensure_ping")
    assert r.returncode == 0, r.stderr
    assert len(calls) == 1 and calls[0].startswith("install ") and "iputils-ping" in calls[0], calls
    assert LOCK in calls[0], calls


def test_python_from_the_system_lists_waits_for_the_dpkg_lock(tmp_path):
    seen = tmp_path / "seen"
    stubs = (f'detect_python() {{ [ -e "{seen}" ] && {{ PYBIN=python3.12; return 0; }}; : > "{seen}"; return 1; }}\n'
             "confirm() { return 0; }")
    r, calls = _run(tmp_path, stubs + "\n" + _func(flat(), "ensure_python") + "\nensure_python")
    assert r.returncode == 0, r.stderr
    assert [c.split()[0] for c in calls] == ["update", "install"], calls
    assert all(LOCK in c for c in calls), calls
