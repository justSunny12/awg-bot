"""Шлюз в `awg-bot reconfigure` (awg-bot.sh `cmd_reconfigure`): конец перенастройки — агент на связи, затем одно
чтение «администратор есть» (`cli_tool status --joined`) и строка по его исходу; `--join` — только шлюзу, только
с токеном и только окружением; токен в окружении — только у инструмента сопряжения.

Настоящие `cmd_reconfigure`, `join_step`, `bot_step_why`, роль установки; шаги, вывод и инструмент терминала —
журналом. Окружение шагов смотрит дочерний процесс (`env`), как его увидели бы runuser и прочие дети.

Цена ошибки: «Готово» при молчащем агенте — шлюз без управления выглядит перенастроенным; «не подключён» при
неответившем чтении — человек выпускает команду для исправного шлюза; строки канала в конце — шум, которого
никто не просил; `--join` на сервере AWG — перенастройка сервера под видом подключения; токен в argv или в
окружении шагов — виден в ps и в окружении каждого ребёнка установки.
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
SRC = flat()
STUBS = ("require_root", "require_installed", "ensure_resolver_sets", "ensure_fw_tools", "ensure_time_sync", "ensure_awg_kernel", "ensure_python",
         "ensure_venv_ready", "ensure_ping", "build_venv", "parts_users", "parts_dirs", "install_unit",
         "cleanup_delivery", "agent_mark_put", "configure_topology", "configure_topology_auto", "ensure_awg_server",
         "ensure_resolver", "tty_here", "bot_step", "print_map", "admin_first_code", "release_first_keep",
         "server_tail")
# шаги, которые спрашивают окружение дочерним процессом: токена там быть не должно
PEEKING = ("seed_conf", "agent_up")
MARKS = ("OK", "WARN", "DIE", "ENV", "LOG", "require_root")


class Run:
    def __init__(self, rc: int, lines: list[str]) -> None:
        self.rc, self.lines = rc, lines

    def names(self) -> list[str]:
        return [s.split()[0] for s in self.lines if not s.startswith(MARKS)]

    def said(self, mark: str) -> list[str]:
        return [s[len(mark) + 1:] for s in self.lines if s.startswith(mark + " ")]


def run(tmp_path: Path, *args: str, role: str | None = "gateway", token: str = "", ready_rc: int = 0,
        joined_rc: int = 0, join_rc: int = 0, going: str = "") -> Run:
    """`role` — роль в core.env (None — установки нет); `token` — AWG_JOIN_TOKEN окружением; `ready_rc` — дождались
    ли сокета агента; `joined_rc` — исход `status --joined`; `join_rc` — исход инструмента сопряжения; `going` —
    что печатает `join --going` (номер идущего сопряжения или пусто)."""
    inst = tmp_path / "opt"
    (inst / "awgbot").mkdir(parents=True, exist_ok=True)
    (inst / "awgbot" / "__main__.py").write_text("# main\n", encoding="utf-8")
    if role is not None:
        put_core_env(tmp_path / "etc", role)
    log = tmp_path / "steps.log"
    peek = (f'if /usr/bin/env | grep -q "^AWG_JOIN_TOKEN="; then echo "ENV $1 yes" >> "{log}"; '
            f'else echo "ENV $1 no" >> "{log}"; fi')
    steps = "".join(f'{n}() {{ echo "{n} $*" >> "{log}"; }}\n' for n in STUBS)
    steps += f"_peek() {{ {peek}; }}\n"
    steps += "".join(f'{n}() {{ echo "{n} $*" >> "{log}"; _peek {n}; }}\n' for n in PEEKING)
    steps += f'core_env_seed() {{ echo "core_env_seed $1" >> "{log}"; }}\n'
    steps += f'core_first_up() {{ echo core_first_up >> "{log}"; CORE_UP=active; }}\n'
    steps += f'agent_ready() {{ echo "agent_ready" >> "{log}"; return {ready_rc}; }}\n'
    steps += (f'cli_tool() {{ echo "cli_tool $*" >> "{log}"; _peek "cli_tool_$1"; '
              f'case "$*" in "status --joined") return {joined_rc} ;; join) return {join_rc} ;; '
              f'"join --going") printf "%s" "{going}" ;; esac; }}\n')
    prog = "\n".join([
        "set -euo pipefail", core_globals(tmp_path), etc_globals(tmp_path, etc=tmp_path / "etc"),
        f'INSTALL_DIR="{inst}"; DATA_DIR="{tmp_path / "data"}"; UNIT_PATH="{tmp_path / "awg-bot.service"}"',
        'GW_JOIN=""; CORE_ENV_CHANGED=0; ADVANCED=0',
        f'die() {{ echo "DIE $*" >> "{log}"; exit 1; }}; ok() {{ echo "OK $*" >> "{log}"; }}',
        f'warn() {{ echo "WARN $*" >> "{log}"; }}; log() {{ echo "LOG $*" >> "{log}"; }}; sleep() {{ :; }}',
        f'systemctl() {{ return 0; }}', core_funcs(SRC), steps,
        *(sh_func(SRC, n) for n in ("install_role", "is_gateway_role", "bot_step_why", "join_step", "cmd_reconfigure")),
        GATE_OFF, "cmd_reconfigure " + " ".join(args)])
    env = {"PATH": "/usr/bin:/bin"}
    if token:
        env["AWG_JOIN_TOKEN"] = token
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env=env)
    assert not r.stderr.strip(), r.stderr
    return Run(r.returncode, log.read_text(encoding="utf-8").splitlines() if log.exists() else [])


def _core_env(tmp_path: Path) -> bytes | None:
    p = tmp_path / "etc" / "core" / "core.env"
    return p.read_bytes() if p.exists() else None


# ── конец перенастройки шлюза ───────────────────────────────────────────────

@pytest.mark.parametrize("joined_rc, hint", [(0, False), (1, True), (2, False), (3, False)],
                         ids=["admin", "no-admin", "unknown", "agent-gone"])
def test_the_end_of_a_gateway_reconfigure_is_ready_and_a_hint_only_without_the_admin(tmp_path, joined_rc, hint):
    got = run(tmp_path, joined_rc=joined_rc)
    assert got.rc == 0 and not got.said("DIE"), got.lines
    names = got.names()
    reads = ["cli_tool status --joined"] + (["cli_tool join --going"] if hint else [])
    assert names[-3 - len(reads):] == ["agent_up", "cleanup_delivery", "agent_ready", *["cli_tool"] * len(reads)], \
        got.lines
    assert [s for s in got.lines if s.startswith("cli_tool ")] == reads, \
        "в конце — чтение «администратор есть» и, без него, чтение идущего сопряжения; строк канала и status нет"
    assert len(got.said("OK")) == 1, got.lines
    warns = got.said("WARN")
    assert bool(warns) is hint and len(warns) <= 1, got.lines
    if hint:
        said = [s for s in got.lines if s.startswith(("OK ", "WARN "))]
        assert got.lines[-1].startswith("WARN") and said[-2].startswith("OK"), "строка — следом за «Готово»"


def test_a_silent_agent_ends_the_reconfigure_with_one_without_ready_and_names_its_journal(tmp_path):
    got = run(tmp_path, ready_rc=1)
    assert got.rc == 1 and not got.said("OK"), got.lines
    assert "cli_tool" not in got.names(), "агента, который молчит, не спрашивают"
    assert f"journalctl -u {AGENT}" in got.said("WARN")[-1], got.lines


# ── --join: только шлюзу, только целиком ───────────────────────────────────

@pytest.mark.parametrize("args, role, token", [
    (("--join",), "server", TOKEN),
    (("--first-run", "--join"), None, TOKEN),
    (("--join",), "gateway", ""),
    (("--first-run", "--role", "gateway", "--join"), None, ""),
], ids=["on-a-server", "first-run-without-role-on-a-clean-host", "empty-token-on-a-gateway",
        "first-run-empty-token"])
def test_a_join_off_a_gateway_or_without_a_token_is_refused_before_the_first_step(tmp_path, args, role, token):
    got = run(tmp_path, *args, role=role, token=token)
    assert got.rc == 1 and len(got.said("DIE")) == 1, got.lines
    assert got.names() == [], "ни шага, ни записи роли в core.env"
    if role is None:
        assert _core_env(tmp_path) is None, "core.env заведён"


def test_the_join_refusals_are_one_rule(tmp_path):
    seen = set()
    for i, (args, role, token) in enumerate([(("--join",), "server", TOKEN), (("--first-run", "--join"), None, TOKEN),
                                              (("--join",), "gateway", "")]):
        here = tmp_path / str(i); here.mkdir()
        seen.add(tuple(run(here, *args, role=role, token=token).said("DIE")))
    assert len(seen) == 1, seen


def test_a_server_install_without_the_join_does_not_see_the_refusal(tmp_path):
    got = run(tmp_path, role="server", token=TOKEN)
    assert got.rc == 0 and not got.said("DIE"), got.lines


# ── токен: не в argv, в окружении — только у инструмента ────────────────────

@pytest.mark.parametrize("role", ["gateway", None], ids=["reconfigure", "first-run"])
def test_a_value_after_the_join_is_out_of_form_and_not_repeated(tmp_path, role):
    args = ("--join", TOKEN) if role else ("--first-run", "--role", "gateway", "--join", TOKEN)
    got = run(tmp_path, *args, role=role)
    assert got.rc == 1 and got.said("DIE") and got.names() == [], got.lines
    assert not [s for s in got.lines if TOKEN in s], got.lines


def test_the_token_is_in_the_environment_of_the_join_tool_only(tmp_path):
    got = run(tmp_path, "--first-run", "--role", "gateway", "--join", "--cleanup", str(tmp_path / "d"),
              str(tmp_path / "a.tgz"), role=None, token=TOKEN)
    assert got.rc == 0 and not got.said("DIE"), got.lines
    env = got.said("ENV")
    assert "seed_conf no" in env and "agent_up no" in env, env
    assert env[-1] == "cli_tool_join yes", env
    assert not [s for s in got.lines if TOKEN in s], "токен в аргументах шага"


def test_a_token_in_the_environment_of_a_plain_reconfigure_reaches_no_step(tmp_path):
    got = run(tmp_path, token=TOKEN)
    assert got.rc == 0
    assert [e for e in got.said("ENV") if e.endswith(" yes")] == [], got.lines


def test_a_gateway_reconfigure_with_a_pairing_going_points_to_the_status_and_not_to_a_new_command(tmp_path):
    """Администратора ещё нет, а сопряжение идёт (`join --going` дал номер): новая команда сменила бы код идущей —
    строка ведёт к `status`, где код, а не к боту сервера."""
    got = run(tmp_path, joined_rc=1, going="0123456789abcdef")
    assert got.rc == 0 and not got.said("DIE") and not got.said("WARN"), got.lines
    assert got.lines[-1].startswith("LOG") and "sudo awg-bot status" in got.lines[-1], got.lines
    assert [s for s in got.lines if s.startswith("cli_tool ")][-1] == "cli_tool join --going" and got.said("OK"), \
        got.lines
