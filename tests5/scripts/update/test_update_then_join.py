"""Вторая половина обновления шлюза с подключением (install/lib/update.sh, `AWG_UPDATE_THEN_JOIN` от установщика):
сменой процесса — служебный `__join` новым кодом, токен — окружением AWG_JOIN_TOKEN, в argv его нет. Без
подключения — ничего.

Цена ошибки: глагол, которого нет, — обновлённый шлюз остаётся неподключённым со справкой на экране; токен в
argv — виден в ps.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import LIB_DIR, fake_cmd

pytestmark = pytest.mark.unit

TOKEN = "AWGJ1.DUMMYTOKENDUMMYTOKEN"
START = '    if [[ -n "${AWG_UPDATE_THEN_JOIN:-}" ]]; then\n'


def _fragment() -> str:
    src = (LIB_DIR / "update.sh").read_text(encoding="utf-8")
    assert src.count(START) == 1, "ветка подключения после обновления сменилась — тест устарел"
    return START + src.split(START, 1)[1].split("\n    fi\n", 1)[0] + "\n    fi\n"


def _run(tmp_path: Path, join: str) -> tuple[subprocess.CompletedProcess, list[str]]:
    log = tmp_path / "calls.log"
    me = tmp_path / "awg-bot.sh"
    fake_cmd(me, f'#!/bin/sh\nfor a in "$@"; do echo "ARG $a" >> "{log}"; done\n'
                 f'echo "TOK=${{AWG_JOIN_TOKEN-}}" >> "{log}"\n')
    prog = f'set -euo pipefail\nSELF_PATH="{me}"\n' + _fragment() + "echo AFTER\n"
    env = {"PATH": "/usr/bin:/bin"}
    if join:
        env["AWG_UPDATE_THEN_JOIN"] = join
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=10, env=env)
    return r, (log.read_text(encoding="utf-8").splitlines() if log.exists() else [])


def test_the_join_after_the_update_is_the_service_verb_with_the_token_in_the_environment(tmp_path):
    r, calls = _run(tmp_path, TOKEN)
    assert r.returncode == 0, r.stderr
    assert calls == ["ARG __join", f"TOK={TOKEN}"], calls
    assert "AFTER" not in r.stdout, "подключение — сменой процесса"


def test_without_a_join_nothing_is_called(tmp_path):
    r, calls = _run(tmp_path, "")
    assert r.returncode == 0 and calls == [] and "AFTER" in r.stdout
