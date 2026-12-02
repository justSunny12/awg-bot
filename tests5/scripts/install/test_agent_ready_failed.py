"""Агент не встаёт: ожидание сокета (install/lib/parts.sh `agent_ready`) при уже упавшем юните не тянется полный
срок, а причина — одной строкой у вызывающего, без строк `agent_up` и `agent_ready` об одном и том же.

Настоящие `agent_up`, `agent_ready`, `bot_step_why` и ветка шлюза `cmd_reconfigure`; прочие шаги — журнал.
`systemctl` — подставной: `is-failed` и `is-active` отвечают по состоянию юнита; `sleep` — журнал (число пауз и
есть длина ожидания, часов в тесте нет).

Цена ошибки: минута тишины у человека, когда агент уже упал, и три строки об одном.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_funcs, core_globals, etc_globals, put_core_env, sh_func
from tests5.scripts._parts import GATE_OFF, STUBS, _func
from tests5.scripts.install.test_reconfigure_gw_join import SRC

pytestmark = pytest.mark.unit

AGENT = "awg-agent"


def _run(tmp_path: Path, state: str, *, ready_s: int = 5) -> tuple[int, list[str]]:
    """`state` — что юнит агента: `failed` (упал, повторов нет) или `activating` (ещё встаёт)."""
    inst = tmp_path / "opt"
    (inst / "awgbot").mkdir(parents=True, exist_ok=True)
    (inst / "awgbot" / "__main__.py").write_text("# main\n", encoding="utf-8")
    put_core_env(tmp_path / "etc", "gateway")
    log = tmp_path / "steps.log"
    stubs = [n for n in (*STUBS, "require_installed", "build_venv") if n not in ("agent_up", "systemctl", "sleep", "warn", "log")]
    steps = "".join(f'{n}() {{ echo "{n} $*" >> "{log}"; }}\n' for n in stubs)
    steps += f'core_env_seed() {{ echo "core_env_seed $1" >> "{log}"; }}\n'
    steps += f'cli_tool() {{ echo "cli_tool $*" >> "{log}"; }}\n'
    failed = 0 if state == "failed" else 1
    prog = "\n".join([
        "set -euo pipefail", core_globals(tmp_path), etc_globals(tmp_path, etc=tmp_path / "etc"),
        f'INSTALL_DIR="{inst}"; DATA_DIR="{tmp_path / "data"}"; UNIT_PATH="{tmp_path / "awg-bot.service"}"',
        f'GW_JOIN=""; CORE_ENV_CHANGED=0; ADVANCED=0; AGENT_SERVICE={AGENT}; AGENT_SOCK="{tmp_path / "no.sock"}"',
        f"AGENT_READY_S={ready_s}",
        f'die() {{ echo "DIE $*" >> "{log}"; exit 1; }}; ok() {{ echo "OK $*" >> "{log}"; }}',
        f'warn() {{ echo "WARN $*" >> "{log}"; }}; log() {{ echo "LOG $*" >> "{log}"; }}',
        f'sleep() {{ echo "sleep" >> "{log}"; }}',
        f'systemctl() {{ case "$1" in is-failed) return {failed} ;; is-active) return 1 ;; esac; return 0; }}',
        core_funcs(SRC), steps,
        *(sh_func(SRC, n) for n in ("install_role", "is_gateway_role", "bot_step_why", "agent_up", "agent_ready",
                                     "cmd_reconfigure")),
        GATE_OFF, "cmd_reconfigure"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
    assert not r.stderr.strip(), r.stderr
    return r.returncode, log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def _said(lines: list[str]) -> list[str]:
    return [s for s in lines if s.startswith(("WARN", "DIE", "OK"))]


def test_a_failed_agent_unit_ends_the_wait_at_once_with_one_line(tmp_path):
    rc, lines = _run(tmp_path, "failed", ready_s=60)
    assert rc == 1, lines
    assert lines.count("sleep") <= 1, "сокета ждали, хотя юнит уже упал"
    said = _said(lines)
    assert len(said) == 1 and said[0].startswith("WARN") and f"journalctl -u {AGENT}" in said[0], lines
    assert not any(s.startswith("cli_tool") for s in lines), "упавшего агента не спрашивают"


def test_an_agent_still_starting_is_waited_for_the_whole_term_and_said_once(tmp_path):
    rc, lines = _run(tmp_path, "activating", ready_s=3)
    assert rc == 1, lines
    assert lines.count("sleep") == 1 + 3, "агент ещё встаёт — срок ждём целиком"
    assert len(_said(lines)) == 1, lines


def test_a_restart_of_a_running_agent_that_did_not_come_back_is_still_said(tmp_path):
    """`agent_up try` за собой ожидания не зовёт: строка о неактивном после перезапуска агенте у неё остаётся.
    Работал до перезапуска (первое `is-active` — да), после — нет."""
    log, was = tmp_path / "up.log", tmp_path / "was-up"
    prog = "\n".join([
        "set -euo pipefail", f"AGENT_SERVICE={AGENT}",
        f'ok() {{ echo "OK $*" >> "{log}"; }}; warn() {{ echo "WARN $*" >> "{log}"; }}; log() {{ :; }}; sleep() {{ :; }}',
        f'systemctl() {{ case "$1" in is-active) [ -e "{was}" ] && return 1; : > "{was}"; return 0 ;; esac; return 0; }}',
        _func(SRC, "agent_up"), "agent_up try"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=20, env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    said = log.read_text(encoding="utf-8").splitlines()
    assert len(said) == 1 and said[0].startswith("WARN") and f"journalctl -u {AGENT}" in said[0], said
