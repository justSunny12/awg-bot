"""awg-bot.sh: у роли «шлюз» нет своих update, rollback и admin.

Версию парка ведёт сервер AWG: обновление — «⬆️ Обновления» в его боте, возврат —
`awg-bot rollback` на нём, шлюзы следом; администраторов шлюза назначает он же. На
шлюзе эти глаголы отказывают до любых действий; служебный вход обновления `__update`
(его зовут служба хоста и установщик) остаётся у обеих ролей. Роль не прочитана — не
шлюз, как у прочих проверок роли.

Цена ошибки: шлюз, обновлённый или возвращённый мимо сервера, — на чужих ключах и
версии парка; администратор шлюза, назначенный с его же терминала, — мимо сервера.
Разбор глагола — настоящий из скрипта, тела команд — подставные с журналом вызовов.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_funcs, core_globals, etc_globals, flat, put_core_env, sh_func

pytestmark = pytest.mark.unit


def _dispatch(src: str) -> str:
    m = re.search(r'^VERB="\$\{1:-\}"; shift \|\| true\ncase "\$VERB" in\n.*?^esac$', src, re.S | re.M)
    assert m, "разбор глагола не найден — тест устарел"
    return m.group(0)


def _run(tmp_path: Path, role: str | None, *argv: str) -> tuple[subprocess.CompletedProcess, list[str]]:
    put_core_env(tmp_path / "etc", role)
    log = tmp_path / "calls.log"
    src = flat()
    words = re.search(r"^GW_FLEET_ONLY=.*$", src, re.M)
    assert words, "строки отказа шлюза нет — тест устарел"
    prog = "\n".join([
        "set -euo pipefail", core_globals(tmp_path), etc_globals(tmp_path, etc=tmp_path / "etc"),
        'die() { echo "DIE $*" >&2; exit 1; }', 'require_root() { :; }', 'update_mark_clear() { :; }',
        *(f'{name}() {{ echo "{name} $*" >> "{log}"; }}' for name in ("then_join_hold", "cmd_update", "cmd_rollback",
                                                                      "cli_tool")),
        core_funcs(src), words.group(0),
        *(sh_func(src, n) for n in ("install_role", "is_gateway_role", "gw_refuse", "cmd_update_human",
                                    "cmd_rollback_human", "cmd_admin")),
        _dispatch(src)])
    r = subprocess.run(["bash", "-c", prog, "awg-bot", *argv], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin"})
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return r, calls


HUMAN = [("update", "x.tgz"), ("update", "--unsigned", "x.tgz"), ("rollback",), ("rollback", "--forget"),
         ("admin", "code"), ("admin", "code", "--add")]


@pytest.mark.parametrize("argv", HUMAN, ids=" ".join)
def test_on_a_gateway_the_fleet_verbs_refuse_before_anything(tmp_path, argv):
    r, calls = _run(tmp_path, "gateway", *argv)
    assert r.returncode == 1 and r.stderr.startswith("DIE "), r.stdout + r.stderr
    assert r.stderr.count("\n") == 1, "отказ — одной строкой"
    assert calls == [], f"на шлюзе что-то начато: {calls}"


@pytest.mark.parametrize("argv", HUMAN, ids=" ".join)
@pytest.mark.parametrize("role", ["server", None], ids=["server", "role-unread"])
def test_on_a_server_or_an_unread_role_the_verbs_go_on(tmp_path, argv, role):
    r, calls = _run(tmp_path, role, *argv)
    assert r.returncode == 0, r.stdout + r.stderr
    want = {"update": "cmd_update", "rollback": "cmd_rollback", "admin": "cli_tool admin"}[argv[0]]
    assert [c.rstrip() for c in calls if not c.startswith("then_join_hold")] == [f"{want} {' '.join(argv[1:])}".rstrip()]


def test_the_update_by_hand_keeps_the_join_token_step(tmp_path):
    """Сервер: update человека — тот же вход, что и раньше (токен подключения — этому процессу)."""
    _, calls = _run(tmp_path, "server", "update", "x.tgz")
    assert calls == ["then_join_hold ", "cmd_update x.tgz"], calls


@pytest.mark.parametrize("role", ["gateway", "server"])
def test_the_service_entry_of_the_update_works_on_both_roles(tmp_path, role):
    """`__update` зовут служба хоста и установщик поверх шлюза: роли он не сверяет."""
    r, calls = _run(tmp_path, role, "__update", "--unsigned", "x.tgz")
    assert r.returncode == 0, r.stdout + r.stderr
    assert calls == ["then_join_hold ", "cmd_update --unsigned x.tgz"], calls


def test_the_gateway_refusals_name_the_server_and_not_a_command_of_the_gateway(tmp_path):
    for argv in (("update",), ("rollback",), ("admin", "code")):
        r, _ = _run(tmp_path / argv[0], "gateway", *argv)
        assert "сервер" in r.stderr, r.stderr
    upd, _ = _run(tmp_path / "u2", "gateway", "update")
    adm, _ = _run(tmp_path / "a2", "gateway", "admin", "code")
    assert upd.stderr != adm.stderr, "у admin — свой довод"


# ── справка и карта установки ────────────────────────────────────────────────

def test_the_usage_marks_update_rollback_and_admin_code_as_server_commands():
    usage = sh_func(flat(), "usage")
    for verb in ("update", "rollback", "admin"):
        m = re.search(rf"^  awg-bot {verb}\b.*?(?=^  awg-bot |^EOF)", usage, re.S | re.M)
        assert m and "сервер:" in m.group(0), verb
    assert "__update" not in usage, "служебный вход — не для человека"


def _map(tmp_path: Path, role: str) -> str:
    put_core_env(tmp_path / "etc", role)
    src = flat()
    prog = "\n".join([
        core_globals(tmp_path), etc_globals(tmp_path, etc=tmp_path / "etc"), core_funcs(src),
        f'INSTALL_DIR="{tmp_path}/opt"; DATA_DIR="{tmp_path}/data"; UNIT_PATH="{tmp_path}/awg-bot.service"',
        *(sh_func(src, n) for n in ("install_role", "is_gateway_role")),
        'ok() { echo "$*"; }; warn() { echo "$*"; }; log() { echo "$*"; }', sh_func(src, "print_map"),
        "print_map active"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin"})
    return r.stdout


@pytest.mark.parametrize("role", ["gateway", "server"])
def test_the_install_map_names_the_fleet_commands_only_on_a_server(tmp_path, role):
    text = _map(tmp_path, role)
    assert "awg-bot status" in text, text
    for line in ("awg-bot admin code", "awg-bot update", "awg-bot rollback"):
        assert (line in text) == (role == "server"), (role, line)
