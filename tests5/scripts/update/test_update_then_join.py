"""Вторая половина обновления шлюза с подключением (install/lib/updpost.sh, `AWG_UPDATE_THEN_JOIN` от установщика):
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
    src = (LIB_DIR / "updpost.sh").read_text(encoding="utf-8")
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


def test_the_second_half_keeps_the_join_token_from_its_children_and_still_hands_it_to_the_join(tmp_path):
    """`__post_update` зовёт pip, apt и сборку ядра: токен в их окружении — в журналах и отчётах о сбоях."""
    from tests5.scripts._parts import CLI, _func
    log = tmp_path / "calls.log"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("pip", "apt-get", "awg-kernel-install.sh"):
        fake_cmd(bin_dir / name, f'#!/bin/sh\necho "{name} TOK=${{AWG_UPDATE_THEN_JOIN-}}" >> "{log}"\n')
    me = tmp_path / "awg-bot.sh"
    fake_cmd(me, f'#!/bin/sh\necho "join TOK=${{AWG_JOIN_TOKEN-}} THEN=${{AWG_UPDATE_THEN_JOIN-}}" >> "{log}"\n')
    prog = "\n".join(["set -euo pipefail", 'AWG_UPDATE_THEN_JOIN="${AWG_UPDATE_THEN_JOIN:-}"',
                      _func(CLI, "then_join_hold"), "then_join_hold",
                      "pip install DUMMY", "apt-get install DUMMY", "awg-kernel-install.sh install",
                      f'SELF_PATH="{me}"', _fragment()])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=10,
                       env={"PATH": f"{bin_dir}:/usr/bin:/bin", "AWG_UPDATE_THEN_JOIN": TOKEN})
    assert r.returncode == 0, r.stderr
    calls = log.read_text(encoding="utf-8").splitlines()
    assert calls == ["pip TOK=", "apt-get TOK=", "awg-kernel-install.sh TOK=", f"join TOK={TOKEN} THEN="], calls


def test_the_second_half_takes_the_token_out_of_the_environment_first():
    from tests5.scripts._parts import CLI
    line = next(ln for ln in CLI.splitlines() if ln.strip().startswith("__post_update)"))
    assert line.split(")", 1)[1].split(";")[0].strip() == "then_join_hold", line


def _exec_line() -> str:
    src = (LIB_DIR / "update.sh").read_text(encoding="utf-8")
    lines = [ln.strip() for ln in src.splitlines() if 'exec "$INSTALL_DIR/awg-bot.sh" __post_update' in ln]
    assert len(lines) == 1, lines
    return lines[0]


def test_the_first_half_keeps_the_join_token_from_its_children_and_hands_it_to_the_second(tmp_path):
    """Первая половина тоже зовёт pip, apt и сборку ядра; вторая получает токен приставкой у exec."""
    from tests5.scripts._parts import CLI, _func
    log = tmp_path / "calls.log"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("pip", "apt-get", "awg-kernel-install.sh"):
        fake_cmd(bin_dir / name, f'#!/bin/sh\necho "{name} TOK=${{AWG_UPDATE_THEN_JOIN-}}" >> "{log}"\n')
    inst = tmp_path / "opt"
    inst.mkdir()
    fake_cmd(inst / "awg-bot.sh", f'#!/bin/sh\necho "$1 TOK=${{AWG_UPDATE_THEN_JOIN-}}" >> "{log}"\n')
    prog = "\n".join(["set -euo pipefail", 'AWG_UPDATE_THEN_JOIN="${AWG_UPDATE_THEN_JOIN:-}"',
                      _func(CLI, "then_join_hold"), "then_join_hold",
                      "pip install DUMMY", "apt-get install DUMMY", "awg-kernel-install.sh install",
                      f'INSTALL_DIR="{inst}"; wipe=0', _exec_line()])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=10,
                       env={"PATH": f"{bin_dir}:/usr/bin:/bin", "AWG_UPDATE_THEN_JOIN": TOKEN})
    assert r.returncode == 0, r.stderr
    calls = log.read_text(encoding="utf-8").splitlines()
    assert calls == ["pip TOK=", "apt-get TOK=", "awg-kernel-install.sh TOK=", f"__post_update TOK={TOKEN}"], calls


def test_the_update_verb_takes_the_token_out_of_the_environment_first():
    from tests5.scripts._parts import CLI, _func
    verbs = CLI.split('case "$VERB" in', 1)[1]
    # служебный вход — сразу; update человека — после отказа шлюзу по роли, до тела обновления
    line = next(ln for ln in verbs.splitlines() if ln.strip().startswith("__update)"))
    assert line.split(")", 1)[1].split(";")[0].strip() == "then_join_hold", line
    human = _func(CLI, "cmd_update_human")
    assert human.index("gw_refuse") < human.index("then_join_hold") < human.index("cmd_update \"$@\""), human
