"""Служебный глагол шлюза `__join [--going]` (awg-bot.sh `cmd_gw_join`): зовут установщик (агент стоит) и вторая
половина обновления. Только шлюз; без токена в окружении — отказ формы; агент не активен — поднят до сопряжения;
`--going` — номер идущего сопряжения, токен не нужен. Код — инструмента.

Настоящие `cmd_gw_join`, `join_step`, `bot_step_why`, роль установки; systemctl, запуск агента и инструмент
терминала — журналом.

Цена ошибки: сопряжение, позванное на сервере AWG, — команда шлюза на чужом хосте; без поднятого агента
инструменту некого спросить; код, потерянный по дороге, — установщик сказал бы «подключён» про отказ.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_funcs, core_value, etc_globals, flat, put_core_env, sh_func

pytestmark = pytest.mark.unit

AGENT = core_value("AGENT_SERVICE")
TOKEN = "AWGJ1.DUMMYTOKENDUMMYTOKEN"
SRC = flat()


def _verb(tmp_path: Path, *args: str, role: str = "gateway", token: str = TOKEN, active: bool = True,
          ready_rc: int = 0, tool_rc: int = 0) -> tuple[int, list[str], list[str]]:
    put_core_env(tmp_path / "etc", role)
    log, toks = tmp_path / "steps.log", tmp_path / "tokens.log"
    prog = "\n".join([
        "set -euo pipefail", etc_globals(tmp_path, etc=tmp_path / "etc"),
        f'INSTALL_DIR="{tmp_path / "opt"}"; DATA_DIR="{tmp_path / "data"}"; AGENT_SERVICE="{AGENT}"; CORE_SERVICE=awg-core',
        f'die() {{ echo "DIE $*" >> "{log}"; exit 1; }}; require_root() {{ :; }}',
        f'systemctl() {{ echo "systemctl $*" >> "{log}"; [[ "$1" == is-active ]] && return {0 if active else 3}; }}',
        f'agent_up() {{ echo agent_up >> "{log}"; }}',
        f'agent_ready() {{ echo agent_ready >> "{log}"; return {ready_rc}; }}',
        f'cli_tool() {{ echo "cli_tool $*" >> "{log}"; printf "%s\\n" "${{AWG_JOIN_TOKEN-}}" >> "{toks}"; '
        f'return {tool_rc}; }}',
        core_funcs(SRC), *(sh_func(SRC, n) for n in ("install_role", "is_gateway_role", "bot_step_why", "join_step",
                                                    "cmd_gw_join")),
        f'rc=0; cmd_gw_join {" ".join(args)} || rc=$?; echo "rc=$rc"'])
    env = {"PATH": "/usr/bin:/bin"}
    if token:
        env["AWG_JOIN_TOKEN"] = token
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env=env)
    rc = int(r.stdout.strip().rsplit("rc=", 1)[1]) if "rc=" in r.stdout else r.returncode
    steps = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    tokens = toks.read_text(encoding="utf-8").splitlines() if toks.exists() else []
    return rc, [s for s in steps if not s.startswith("systemctl")], tokens


def test_on_a_server_it_is_refused_without_the_tool(tmp_path):
    for args in ((), ("--going",)):
        here = tmp_path / ("going" if args else "join"); here.mkdir()
        rc, steps, _ = _verb(here, *args, role="server")
        assert rc != 0 and steps and steps[-1].startswith("DIE"), steps
        assert not [s for s in steps if s.startswith(("cli_tool", "agent_"))], steps


@pytest.mark.parametrize("args, token", [((), ""), (("extra",), TOKEN), (("--going", "x"), TOKEN)],
                         ids=["no-token", "extra-arg", "going-extra"])
def test_out_of_form_it_is_refused_before_the_agent(tmp_path, args, token):
    rc, steps, _ = _verb(tmp_path, *args, token=token)
    assert rc != 0 and steps and steps[-1].startswith("DIE"), steps
    assert not [s for s in steps if s.startswith(("cli_tool", "agent_"))], steps


@pytest.mark.parametrize("active", [True, False])
def test_the_agent_is_raised_only_when_it_is_not_active_and_waited_for_before_the_join(tmp_path, active):
    rc, steps, tokens = _verb(tmp_path, active=active)
    assert rc == 0
    want = ["agent_ready", "cli_tool join"] if active else ["agent_up", "agent_ready", "cli_tool join"]
    assert steps == want, steps
    assert tokens == [TOKEN], "токен до инструмента не дошёл окружением"


def test_a_silent_agent_stops_before_the_join_and_names_its_journal(tmp_path):
    rc, steps, _ = _verb(tmp_path, ready_rc=1)
    assert rc != 0 and "cli_tool join" not in steps
    assert f"journalctl -u {AGENT}" in steps[-1], steps


@pytest.mark.parametrize("tool_rc", [0, 1, 3, 130])
def test_the_code_of_the_tool_is_the_code_of_the_verb(tmp_path, tool_rc):
    assert _verb(tmp_path, tool_rc=tool_rc)[0] == tool_rc


@pytest.mark.parametrize("token", ["", TOKEN], ids=["no-token", "token"])
def test_going_asks_only_the_tool_and_needs_no_token(tmp_path, token):
    rc, steps, _ = _verb(tmp_path, "--going", token=token, active=False, tool_rc=3)
    assert rc == 3 and steps == ["cli_tool join --going"], steps


def test_the_dispatch_hands_the_code_of_the_verb_out():
    assert re.search(r'^    __join\)\s+cmd_gw_join "\$@" && _rc=0 \|\| _rc=\$\?; exit "\$_rc" ;;$', SRC, re.M)
