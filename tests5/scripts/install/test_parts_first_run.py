"""Порядок установки частей (awg-bot.sh `cmd_reconfigure`): пользователи → каталоги → досев → core.env →
юниты → автозагрузка службы хоста и агента → запуск службы хоста → запуск агента → шаг файервола.

Настоящие `cmd_reconfigure`, `install_unit` и `agent_up`; прочие шаги и systemctl — журналом в
один файл, по нему виден порядок.

Цена ошибки: юниты раньше пользователей — части крутят отказ запуска; каталоги после досева —
шаблоны root, агент их не прочтёт; шаг файервола до агента — инструмент файервола ждёт агента и
не ставит проверку входа; бот на автозагрузке от установщика — поднимался бы без токена.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_funcs, core_globals, core_value, etc_globals, flat, put_core_env, sh_func

pytestmark = pytest.mark.unit

CORE = core_value("CORE_SERVICE")
AGENT = core_value("AGENT_SERVICE")
BOT = core_value("SERVICE")
LOGGED = ("require_root", "require_installed", "ensure_resolver_sets", "ensure_awg_kernel", "ensure_python",
          "ensure_venv_ready", "ensure_ping", "build_venv", "parts_users", "parts_dirs", "seed_conf", "core_env_seed",
          "ensure_awg_server", "ensure_resolver", "configure_topology", "configure_topology_auto", "optional_steps",
          "print_map", "cleanup_delivery")
REAL = ("install_role", "is_gateway_role", "part_owner", "part_run", "bot_tool", "agent_tool", "install_unit", "agent_up",
        "cmd_reconfigure")


def _run(tmp_path: Path, role: str, *args: str) -> list[str]:
    inst = tmp_path / "opt"
    (inst / "awgbot").mkdir(parents=True)
    (inst / "awgbot" / "__main__.py").write_text("# main\n", encoding="utf-8")
    py = inst / "venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8"); py.chmod(0o755)     # шлюз подключён
    put_core_env(tmp_path / "etc", role)
    log = tmp_path / "steps.log"
    src = flat()
    steps = "".join(f'{n}() {{ echo "{n}" >> "{log}"; }}\n' for n in LOGGED)
    prog = "\n".join([
        "set -euo pipefail", core_globals(tmp_path), etc_globals(tmp_path, etc=tmp_path / "etc"),
        f'INSTALL_DIR="{inst}"; DATA_DIR="{tmp_path / "data"}"; UNIT_PATH="{tmp_path / "awg-bot.service"}"',
        f'SELF_LINK="{core_value("SELF_LINK")}"; AWG_CONF_DEFAULT="{core_value("AWG_CONF_DEFAULT")}"',
        'GW_JOIN=""; CORE_ENV_CHANGED=0; ADVANCED=0',
        'die() { echo "DIE $*" >&2; exit 1; }; ok() { :; }; warn() { :; }; log() { :; }; sleep() { :; }',
        f'systemctl() {{ echo "systemctl $*" >> "{log}"; return 0; }}', core_funcs(src), steps,
        *(sh_func(src, n) for n in REAL), f"cmd_reconfigure {' '.join(args)}"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stdout + r.stderr
    return [ln for ln in log.read_text(encoding="utf-8").splitlines()
            if not ln.startswith(("systemctl is-active", "systemctl daemon-reload"))]


def _order(steps: list[str], want: list[str]) -> None:
    at = [steps.index(w) for w in want]
    assert at == sorted(at), f"порядок не тот: {steps}"


def test_the_first_server_run_starts_the_agent_before_the_firewall_step(tmp_path):
    steps = _run(tmp_path, "server", "--first-run")
    _order(steps, ["parts_users", "parts_dirs", "seed_conf", "core_env_seed", f"systemctl enable {CORE}",
                   f"systemctl enable {AGENT}", f"systemctl restart {CORE}", f"systemctl restart {AGENT}",
                   "optional_steps", "print_map"])
    assert not [s for s in steps if s.startswith("systemctl") and s.split()[-1] == BOT], \
        f"установщик тронул бота — его включает служба хоста: {steps}"


def test_the_gateway_lays_out_the_parts_and_starts_the_agent(tmp_path):
    steps = _run(tmp_path, "gateway")
    _order(steps, ["parts_users", "parts_dirs", "seed_conf", "core_env_seed", f"systemctl enable {CORE}",
                   f"systemctl enable {AGENT}", f"systemctl restart {AGENT}", "cleanup_delivery"])
    assert not [s for s in steps if s.startswith("systemctl") and s.split()[-1] == BOT], steps


def test_a_reconfigure_lays_out_the_parts_and_restarts_only_a_running_agent(tmp_path):
    steps = _run(tmp_path, "server")
    _order(steps, ["require_installed", "parts_users", "parts_dirs", "seed_conf", "core_env_seed",
                   "configure_topology", f"systemctl try-restart {AGENT}"])
    assert f"systemctl restart {AGENT}" not in steps, steps
    assert not [s for s in steps if s.startswith("systemctl") and s.split()[-1] == BOT], steps
