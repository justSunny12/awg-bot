"""Порядок установки частей (awg-bot.sh `cmd_reconfigure`): пользователи → каталоги → досев → core.env →
юниты → автозагрузка службы хоста и агента → запуск службы хоста → запуск агента → агент на связи →
токен бота → карта → код первого администратора (последним на экране); без терминала первая установка
сервера не начинается; `reconfigure --bot` — только шаг токена.

Настоящие `cmd_reconfigure`, `install_unit`, `agent_up`, `bot_step`, `bot_step_why`, `admin_first_code`; прочие шаги,
systemctl и инструменты терминала (`cli_tool`) — журналом в один файл, по нему виден порядок.

Цена ошибки: юниты раньше пользователей — части крутят отказ запуска; каталоги после досева —
шаблоны root, агент их не прочтёт; шаг токена до агента — инструменту некого спросить; установка,
дошедшая до карты без принятого токена, — сервер без интерфейса управления и без способа назначить
администратора; бот на автозагрузке от установщика — поднимался бы без токена.
"""
from __future__ import annotations

import socket
import subprocess
import tempfile
from pathlib import Path

import pytest

from tests5.kit.shell import core_funcs, core_globals, core_value, etc_globals, flat, put_core_env, sh_func

pytestmark = pytest.mark.unit

CORE = core_value("CORE_SERVICE")
AGENT = core_value("AGENT_SERVICE")
BOT = core_value("SERVICE")
LOGGED = ("require_root", "require_installed", "ensure_resolver_sets", "ensure_awg_kernel", "ensure_python",
          "ensure_venv_ready", "ensure_ping", "build_venv", "parts_users", "parts_dirs", "seed_conf", "core_env_seed",
          "ensure_awg_server", "ensure_resolver", "configure_topology", "configure_topology_auto", "print_map",
          "cleanup_delivery")
REAL = ("install_role", "is_gateway_role", "part_owner", "part_run", "bot_tool", "agent_tool", "install_unit", "agent_up",
        "bot_step", "bot_step_why", "admin_first_code", "cmd_reconfigure")


def _run(tmp_path: Path, role: str, *args: str, put_rc: int = 0, ready_rc: int = 0, rc: int = 0, tty_rc: int = 0,
         token_file: bool = False, code_rc: int = 0) -> list[str]:
    """`put_rc` — исход инструмента токена, `ready_rc` — дождались ли сокета агента, `rc` — ожидаемый код прогона;
    `tty_rc` — есть ли терминал, `token_file` — лежит ли файл токена бота, `code_rc` — исход выпуска кода."""
    inst = tmp_path / "opt"
    (inst / "awgbot").mkdir(parents=True)
    (inst / "awgbot" / "__main__.py").write_text("# main\n", encoding="utf-8")
    py = inst / "venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8"); py.chmod(0o755)     # шлюз подключён
    put_core_env(tmp_path / "etc", role)
    if token_file:
        (tmp_path / "etc" / "core" / "bot.env").write_text("BOT_TOKEN=DUMMY\n", encoding="utf-8")
    log = tmp_path / "steps.log"
    src = flat()
    steps = "".join(f'{n}() {{ echo "{n}" >> "{log}"; }}\n' for n in LOGGED)
    steps += f'agent_ready() {{ echo agent_ready >> "{log}"; return {ready_rc}; }}\n'
    steps += f'tty_here() {{ echo tty_here >> "{log}"; return {tty_rc}; }}\n'
    steps += (f'cli_tool() {{ echo "cli_tool $*" >> "{log}"; [[ "$1 $2" != "adapter put" ]] || return {put_rc}; '
              f'[[ "$1 $2" != "admin code" ]] || return {code_rc}; }}\n')
    prog = "\n".join([
        "set -euo pipefail", core_globals(tmp_path), etc_globals(tmp_path, etc=tmp_path / "etc"),
        f'INSTALL_DIR="{inst}"; DATA_DIR="{tmp_path / "data"}"; UNIT_PATH="{tmp_path / "awg-bot.service"}"',
        f'SELF_LINK="{core_value("SELF_LINK")}"; AWG_CONF_DEFAULT="{core_value("AWG_CONF_DEFAULT")}"',
        'GW_JOIN=""; CORE_ENV_CHANGED=0; ADVANCED=0',
        f'die() {{ echo "DIE $*" >> "{log}"; exit 1; }}; ok() {{ :; }}; warn() {{ echo "WARN $*" >> "{log}"; }}',
        'log() { :; }; sleep() { :; }',
        f'systemctl() {{ echo "systemctl $*" >> "{log}"; return 0; }}', core_funcs(src), steps,
        *(sh_func(src, n) for n in REAL), f"cmd_reconfigure {' '.join(args)}"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == rc, r.stdout + r.stderr
    return [ln for ln in log.read_text(encoding="utf-8").splitlines()
            if not ln.startswith(("systemctl is-active", "systemctl daemon-reload"))]


def _order(steps: list[str], want: list[str]) -> None:
    at = [steps.index(w) for w in want]
    assert at == sorted(at), f"порядок не тот: {steps}"


def test_the_first_server_run_takes_the_token_from_a_running_agent_then_prints_the_first_code(tmp_path):
    steps = _run(tmp_path, "server", "--first-run")
    _order(steps, ["tty_here", "ensure_awg_kernel", "parts_users", "parts_dirs", "seed_conf", "core_env_seed",
                   f"systemctl enable {CORE}", f"systemctl enable {AGENT}", f"systemctl restart {CORE}",
                   f"systemctl restart {AGENT}", "agent_ready", "cli_tool adapter put", "print_map",
                   "cli_tool admin code", "cleanup_delivery"])
    assert not [s for s in steps if s.startswith("systemctl") and s.split()[-1] == BOT], \
        f"установщик тронул бота — его включает служба хоста: {steps}"
    assert not [s for s in steps if "firewall" in s], f"установка тронула файервол: {steps}"


@pytest.mark.parametrize("put_rc, ready_rc", [(1, 0), (3, 0), (0, 1)], ids=["refused", "absent", "agent-silent"])
def test_the_first_server_run_without_an_accepted_token_stops_before_the_code_and_the_map(tmp_path, put_rc, ready_rc):
    steps = _run(tmp_path, "server", "--first-run", put_rc=put_rc, ready_rc=ready_rc, rc=1)
    assert steps[-1].startswith("DIE"), steps
    assert "cli_tool admin code" not in steps and "print_map" not in steps, steps
    assert "cleanup_delivery" in steps, "каталог распаковки остался во временном"
    assert ("cli_tool adapter put" in steps) is (ready_rc == 0), steps


def test_a_refused_first_code_does_not_stop_the_first_run_and_says_how_to_get_it(tmp_path):
    """Код не выпущен (администратор уже назначен — установка поверх сохранённых данных; агент не ответил):
    установка кончается, а строкой — как выпустить код позже."""
    steps = _run(tmp_path, "server", "--first-run", code_rc=1)
    at = steps.index("cli_tool admin code")
    assert steps[at + 1].startswith("WARN") and "awg-bot admin code" in steps[at + 1], steps
    assert "cleanup_delivery" in steps and not [s for s in steps if s.startswith("DIE")], steps


def test_a_given_first_code_says_nothing_more(tmp_path):
    steps = _run(tmp_path, "server", "--first-run")
    assert not [s for s in steps if s.startswith("WARN")], steps


def test_the_first_server_run_without_a_terminal_stops_before_anything_is_put_on_the_host(tmp_path):
    steps = _run(tmp_path, "server", "--first-run", tty_rc=1, rc=1)
    assert steps[-1].startswith("DIE") and "reconfigure --bot" in steps[-1], steps
    assert not [s for s in steps if s.startswith(("ensure_", "build_venv", "parts_", "systemctl"))], steps


def test_a_lying_token_file_makes_the_step_ask_whether_to_keep_it(tmp_path):
    steps = _run(tmp_path, "server", "--first-run", token_file=True)
    assert "cli_tool adapter put --keep" in steps and "cli_tool adapter put" not in steps, steps
    assert "cli_tool admin code" in steps


@pytest.mark.parametrize("put_rc, ready_rc, unit", [(0, 1, AGENT), (3, 0, AGENT), (4, 0, CORE)],
                         ids=["agent-silent", "agent-absent", "core-silent"])
def test_a_silent_part_is_named_with_its_journal_and_not_as_a_missing_token(tmp_path, put_rc, ready_rc, unit):
    for args in (["--first-run"], ["--bot"]):
        here = tmp_path / args[0].strip("-")
        here.mkdir()
        die = _run(here, "server", *args, put_rc=put_rc, ready_rc=ready_rc, rc=1)[-1]
        assert die.startswith("DIE") and f"journalctl -u {unit}" in die, die
        assert "reconfigure --bot" not in die, f"дело не в токене, а установщик просит токен: {die}"


def test_a_token_not_accepted_says_how_to_set_it(tmp_path):
    (tmp_path / "first").mkdir()
    die = _run(tmp_path / "first", "server", "--first-run", put_rc=1, rc=1)[-1]
    assert "reconfigure --bot" in die and "admin code" in die, die
    (tmp_path / "bot").mkdir()
    die = _run(tmp_path / "bot", "server", "--bot", put_rc=1, rc=1)[-1]
    assert "reconfigure --bot" in die and "journalctl" not in die, die


def test_the_bot_flag_runs_only_the_token_step(tmp_path):
    steps = _run(tmp_path, "server", "--bot")
    assert steps == ["require_root", "require_installed", "tty_here", "agent_ready", "cli_tool adapter put"], steps


def test_the_bot_flag_without_an_accepted_token_fails(tmp_path):
    steps = _run(tmp_path, "server", "--bot", put_rc=1, rc=1)
    assert steps[-1].startswith("DIE") and "print_map" not in steps, steps


def test_the_bot_flag_on_the_gateway_is_refused_before_anything(tmp_path):
    steps = _run(tmp_path, "gateway", "--bot", rc=1)
    assert steps[-1].startswith("DIE"), steps
    assert not [s for s in steps if s.startswith(("cli_tool", "agent_ready", "systemctl", "seed_conf"))], steps


def test_the_gateway_lays_out_the_parts_and_starts_the_agent(tmp_path):
    steps = _run(tmp_path, "gateway")
    _order(steps, ["parts_users", "parts_dirs", "seed_conf", "core_env_seed", f"systemctl enable {CORE}",
                   f"systemctl enable {AGENT}", f"systemctl restart {AGENT}", "cleanup_delivery"])
    assert not [s for s in steps if s.startswith("systemctl") and s.split()[-1] == BOT], steps
    assert not [s for s in steps if s.startswith("cli_tool")], "токен бота шлюза ведёт сервер AWG"


def test_a_reconfigure_lays_out_the_parts_and_restarts_only_a_running_agent(tmp_path):
    steps = _run(tmp_path, "server")
    _order(steps, ["require_installed", "parts_users", "parts_dirs", "seed_conf", "core_env_seed",
                   "configure_topology", f"systemctl try-restart {AGENT}"])
    assert f"systemctl restart {AGENT}" not in steps, steps
    assert not [s for s in steps if s.startswith("systemctl") and s.split()[-1] == BOT], steps
    assert not [s for s in steps if s.startswith("cli_tool")], "перенастройка токен не спрашивает"


# ── агент на связи ───────────────────────────────────────────────────────────

def _ready(sock: Path, limit: int) -> subprocess.CompletedProcess:
    prog = "\n".join(["set -euo pipefail", f'AGENT_SOCK="{sock}"; AGENT_READY_S={limit}; AGENT_SERVICE="{AGENT}"',
                      'N=0; sleep() { N=$((N + 1)); }; warn() { echo "WARN $*" >&2; }',
                      sh_func(flat(), "agent_ready"), 'rc=0; agent_ready || rc=$?; echo "rc=$rc slept=$N"'])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin"})


def test_the_agent_is_ready_when_its_socket_is_there():
    here = Path(tempfile.mkdtemp(prefix="awg", dir="/tmp"))      # путь сокета короче предела адреса
    path = here / "agent.sock"
    s = socket.socket(socket.AF_UNIX)
    try:
        s.bind(str(path))
        r = _ready(path, 5)
    finally:
        s.close()
        path.unlink(missing_ok=True)
        here.rmdir()
    assert r.stdout.strip() == "rc=0 slept=0", r.stdout + r.stderr


def test_without_the_socket_the_wait_is_bounded_and_said(tmp_path):
    r = _ready(tmp_path / "agent.sock", 3)
    assert r.stdout.strip() == "rc=1 slept=3" and r.stderr, r.stdout + r.stderr


def test_a_plain_file_in_place_of_the_socket_is_not_the_agent(tmp_path):
    (tmp_path / "agent.sock").write_text("", encoding="utf-8")
    assert _ready(tmp_path / "agent.sock", 2).stdout.strip() == "rc=1 slept=2"


def test_every_function_of_the_script_is_defined_once():
    """Вторая функция с тем же именем молча заменяет первую при разборе: вызывающие первой зовут чужую."""
    import re
    names = re.findall(r"^([a-z_][a-z0-9_]*)\(\) *\{", flat(), re.M)
    twice = sorted({n for n in names if names.count(n) > 1})
    assert twice == [], f"функции определены дважды: {twice}"
