"""Первый прогон шлюза (awg-bot.sh `cmd_reconfigure --first-run --role gateway --join`): шаги поставки без
терминала, метка первой установки агенту до его первого старта, агент на связи, уборка поставки, затем
сопряжение через агента (`join_step` → `tools/join.py`); токен — только окружением.

Настоящие `cmd_reconfigure`, `join_step`, `bot_step_why`, роль установки; прочие шаги, systemctl и инструмент
терминала (`cli_tool`) — журналом в один файл с аргументами: по нему виден порядок и что ушло в argv.

Цена ошибки: шаг, просящий терминал, рвёт установку трубой набора; метка после старта агента — шаги старта не
узнают первую установку поверх оставленной базы; сопряжение до ответа агента — некому принять команду; токен в
argv — виден в ps; отказ сопряжения, снимающий части, — повтор команды ставил бы всё заново.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_funcs, core_globals, core_value, etc_globals, flat, put_core_env, sh_func
from tests5.scripts._parts import GATE_OFF

pytestmark = pytest.mark.unit

AGENT = core_value("AGENT_SERVICE")
TOKEN = "AWGJ1.DUMMYTOKENDUMMYTOKEN"
LOGGED = ("require_root", "require_installed", "ensure_resolver_sets", "ensure_fw_tools", "ensure_time_sync", "ensure_awg_kernel", "ensure_python",
          "ensure_venv_ready", "ensure_ping", "build_venv", "parts_users", "parts_dirs", "seed_conf", "core_env_seed",
          "install_unit", "agent_up", "cleanup_delivery", "release_first_keep", "bot_step", "admin_first_code",
          "print_map", "ensure_awg_server", "ensure_resolver", "configure_topology", "configure_topology_auto",
          "tty_here", "ask", "confirm")
ORDER = ["ensure_resolver_sets", "ensure_fw_tools", "ensure_time_sync", "ensure_awg_kernel", "ensure_python", "ensure_venv_ready", "build_venv",
         "parts_users", "parts_dirs", "seed_conf", "core_env_seed", "agent_mark_put", "install_unit", "agent_up",
         "agent_ready", "cleanup_delivery", "cli_tool"]
SERVER_ONLY = ("tty_here", "ask", "confirm", "bot_step", "release_first_keep", "admin_first_code", "print_map",
               "ensure_awg_server", "ensure_resolver", "ensure_ping")


class Run:
    def __init__(self, rc: int, steps: list[str], tokens: list[str], err: str) -> None:
        self.rc, self.steps, self.tokens, self.err = rc, steps, tokens, err

    def names(self) -> list[str]:
        skip = ("require_root", "systemctl", "DIE", "WARN")
        return [s.split()[0] for s in self.steps if s[:1].strip() and not s.startswith(skip)]

    def die(self) -> str:
        return next((s for s in self.steps if s.startswith("DIE")), "")


def run(tmp_path: Path, *, how: str = "env", join_rc: int = 0, ready_rc: int = 0, mark_rc: int = 0,
        token: str = TOKEN) -> Run:
    """`how` — откуда токен: `env` (установщик: голый `--join` и AWG_JOIN_TOKEN), `argv` (`--join <токен>` — отказ
    формы);
    `join_rc` — исход инструмента сопряжения, `ready_rc` — дождались ли сокета агента, `mark_rc` — легла ли метка."""
    inst = tmp_path / "opt"
    (inst / "awgbot").mkdir(parents=True)
    (inst / "awgbot" / "__main__.py").write_text("# main\n", encoding="utf-8")
    put_core_env(tmp_path / "etc", None)
    log, toks = tmp_path / "steps.log", tmp_path / "tokens.log"
    src = flat()
    steps = "".join(f'{n}() {{ echo "{n} $*" >> "{log}"; }}\n' for n in LOGGED)
    steps += f'agent_ready() {{ echo "agent_ready $*" >> "{log}"; return {ready_rc}; }}\n'
    steps += f'agent_mark_put() {{ echo "agent_mark_put $1" >> "{log}"; return {mark_rc}; }}\n'
    # окружение инструмента — отдельным журналом: в журнале шагов токена быть не должно нигде
    steps += (f'cli_tool() {{ echo "cli_tool $*" >> "{log}"; printf "%s\\n" "${{AWG_JOIN_TOKEN-}}" >> "{toks}"; '
              f'return {join_rc}; }}\n')
    join = "--join" if how == "env" or not token else f"--join {token}"
    prog = "\n".join([
        "set -euo pipefail", core_globals(tmp_path), etc_globals(tmp_path, etc=tmp_path / "etc"),
        f'INSTALL_DIR="{inst}"; DATA_DIR="{tmp_path / "data"}"; UNIT_PATH="{tmp_path / "awg-bot.service"}"',
        'GW_JOIN=""; CORE_ENV_CHANGED=0; ADVANCED=0',
        f'die() {{ echo "DIE $*" >> "{log}"; exit 1; }}; ok() {{ :; }}; warn() {{ echo "WARN $*" >> "{log}"; }}',
        'log() { :; }; sleep() { :; }',
        f'systemctl() {{ echo "systemctl $*" >> "{log}"; return 0; }}', core_funcs(src), steps,
        *(sh_func(src, n) for n in ("install_role", "is_gateway_role", "bot_step_why", "join_step", "cmd_reconfigure")),
        GATE_OFF, f"cmd_reconfigure --first-run --role gateway {join} --cleanup {tmp_path / 'delivery'} {tmp_path / 'a.tgz'}"])
    env = {"PATH": "/usr/bin:/bin"}
    if how == "env" and token:
        env["AWG_JOIN_TOKEN"] = token
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env=env)
    got = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    tokens = toks.read_text(encoding="utf-8").splitlines() if toks.exists() else []
    return Run(r.returncode, got, tokens, r.stderr)


def test_the_first_gateway_run_goes_in_order_and_ends_with_the_join(tmp_path):
    got = run(tmp_path)
    assert got.rc == 0 and not got.die(), got.steps
    assert got.names() == ORDER, got.steps
    assert f"core_env_seed gateway" in got.steps
    assert f"agent_mark_put {tmp_path / 'data'}/.fresh-install" in got.steps, got.steps
    assert got.steps[-1] == "cli_tool join", "сопряжение — инструментом без аргументов"


def test_no_step_asks_the_terminal_or_does_what_only_the_server_does(tmp_path):
    got = run(tmp_path)
    assert not [s for s in got.steps if s.split()[0] in SERVER_ONLY], got.steps


def test_the_token_reaches_the_join_only_in_the_environment(tmp_path):
    got = run(tmp_path)
    assert got.tokens == [TOKEN], got.tokens
    assert not [s for s in got.steps if TOKEN in s], f"токен в аргументах шага: {got.steps}"


def test_a_mark_that_did_not_land_is_a_warning_and_the_run_goes_on(tmp_path):
    got = run(tmp_path, mark_rc=1)
    assert got.rc == 0 and got.names() == ORDER, got.steps
    assert [s for s in got.steps if s.startswith("WARN")], got.steps


def test_a_silent_agent_stops_before_the_join_takes_the_delivery_away_and_names_its_journal(tmp_path):
    got = run(tmp_path, ready_rc=1)
    assert got.rc == 1
    assert "cli_tool join" not in got.steps, got.steps
    assert got.names()[-1] == "cleanup_delivery", got.steps
    assert f"journalctl -u {AGENT}" in got.die(), got.die()


@pytest.mark.parametrize("join_rc", [1, 3])
def test_a_join_that_did_not_end_leaves_the_parts_in_place_and_exits_one(tmp_path, join_rc):
    got = run(tmp_path, join_rc=join_rc)
    assert got.rc == 1 and got.die(), got.steps
    assert not [s for s in got.steps if s.startswith("systemctl") and s.split()[1] in ("stop", "disable")], got.steps
    assert ("journalctl" in got.die()) is (join_rc == 3), got.die()


def test_the_two_join_failures_say_different_things(tmp_path):
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir()
    assert run(tmp_path / "a", join_rc=1).die() != run(tmp_path / "b", join_rc=3).die()


def test_an_interrupted_join_keeps_its_code_and_adds_no_refusal(tmp_path):
    """Ctrl-C: подключение идёт дальше в агенте — строку сказал инструмент, «не подключён» была бы неправдой."""
    got = run(tmp_path, join_rc=130)
    assert got.rc == 130 and not got.die(), got.steps


def test_without_a_join_command_it_is_refused_before_the_first_step(tmp_path):
    got = run(tmp_path, token="")
    assert got.rc == 1 and got.die()
    assert got.names() == [], got.steps
