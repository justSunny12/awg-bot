"""Шов службы хоста и скрипта у роли «шлюз»: каждая команда, которую служба хоста отдаёт установщику, разбирается
`awg-bot.sh` шлюза без отказа по роли и без «неизвестной команды» и доходит до своего тела с теми же словами.

Слова берутся из настоящего вызова службы хоста (подставной хост), разбор глагола и разбор аргументов отката и
уборки — настоящие из скрипта; тела команд — подставные с журналом вызовов.

Цена ошибки: служба хоста зовёт глагол человека (`update`), который у шлюза отказывает по роли, — ни одно
обновление шлюза не проходит, набор ждёт до срока и откатывается; аргумент, которого скрипт не знает, — откат или
уборка снимка у шлюза отказывают каждый раз.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests5.core.update import _make as mk
from tests5.core.update.test_core5_update_apply import HOLD, _apply
from tests5.kit.shell import core_funcs, core_globals, etc_globals, flat, put_core_env, sh_func
from tests5.scripts.update.test_gw_terminal_verbs import _dispatch

pytestmark = pytest.mark.unit

BODIES = {"__update": "cmd_update", "__update_guard": "cmd_update_guard", "__update_commit": "cmd_update_commit",
          "__update_revert": "cmd_update_revert", "__prev_data_sweep": "cmd_prev_data_sweep",
          "__update_settle": "cmd_update_settle"}


@pytest.fixture()
def host(core_system, core_env):
    mk.installer(core_system)
    mk.delivery(core_system, core_env)
    return core_system


def _spawned(host) -> tuple[str, ...]:
    [unit] = mk.spawns(host)
    return mk.command(host, unit)


def _ran(host) -> tuple[str, ...]:
    [run] = host.calls("awg-bot")
    return tuple(run.args)


def _apply_words(host, agent) -> tuple[str, ...]:
    data = mk.archive()
    _apply(agent, data, mk.sign(data), hold=HOLD)
    return _spawned(host)


def _spawn(op: str, **kw):
    def go(host, agent):
        host.program("awg-bot", hang=True, install=False)
        agent.call(f"update.{op}", **kw)
        return _spawned(host)
    return go


def _after(make):
    """Команда выхода юнита (`ExecStopPost=`) — та, что юнит зовёт по выходе установщика."""
    def go(host, agent):
        make(host, agent)
        [unit] = mk.spawns(host)
        [post] = [a.split("=", 2)[2].split() for a in unit.args if a.startswith("--property=ExecStopPost=")]
        assert host.logical(post[0].lstrip("-")) == mk.INSTALLER, post
        return tuple(post[1:])
    return go


def _run(op: str, out: str, **kw):
    def go(host, agent):
        host.program("awg-bot", out=out, code=0, install=False)
        agent.call(f"update.{op}", **kw)
        return _ran(host)
    return go


CASES = {
    "apply": _apply_words,
    "alive": _spawn("alive"),
    "commit": _spawn("commit"),
    "revert": _spawn("revert"),
    "revert-to": _spawn("revert", to="5.0.1"),
    "revert-ready": _run("revert_ready", ""),
    "revert-ready-to": _run("revert_ready", "", to="5.0.1.2"),
    "sweep": _run("prev_sweep", "none\n"),
    "sweep-far": _run("prev_sweep", "none\n", far=True),
    "apply-exit": _after(_apply_words),
    "revert-exit": _after(_spawn("revert")),
}


def _gateway(tmp_path: Path, words: tuple[str, ...]) -> tuple[subprocess.CompletedProcess, list[str]]:
    """Разбор глагола скрипта у роли шлюза; тела — запись в журнал, откат и уборка сначала разбирают аргументы
    своими настоящими разборщиками."""
    put_core_env(tmp_path / "etc", "gateway")
    log = tmp_path / "calls.log"
    src = flat()
    refusal = re.search(r"^GW_FLEET_ONLY=.*$", src, re.M)
    days = re.findall(r"^PREV_DATA(?:_FAR)?_DAYS=[0-9]+", src, re.M)
    assert refusal and len(days) == 2, "строки отказа шлюза или сроков снимка нет — тест устарел"
    note = f'echo "$FUNCNAME $*" >> "{log}"'
    prog = "\n".join([
        "set -euo pipefail", core_globals(tmp_path), etc_globals(tmp_path, etc=tmp_path / "etc"),
        'die() { echo "DIE $*" >&2; exit 1; }', 'warn() { echo "WARN $*" >&2; }', 'require_root() { :; }',
        *(f"{name}() {{ :; }}" for name in ("update_mark_clear", "then_join_hold", "restore_settle_start",
                                             "prev_return_settle_start", "parts_paused_left")),
        *(f"{name}() {{ {note}; }}" for name in ("cmd_update", "cmd_update_guard", "cmd_update_commit",
                                                  "cmd_update_settle")),
        f'cmd_update_revert() {{ revert_args "$@" || return 1; {note}; }}',
        f'cmd_prev_data_sweep() {{ sweep_days "$@" || return 1; {note}; }}',
        core_funcs(src), refusal.group(0), *days,
        *(sh_func(src, n) for n in ("install_role", "is_gateway_role", "gw_refuse", "cmd_update_human",
                                    "cmd_rollback_human", "cmd_admin", "revert_args", "sweep_days")),
        _dispatch(src)])
    r = subprocess.run(["bash", "-c", prog, "awg-bot", *words], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin"})
    return r, (log.read_text(encoding="utf-8").splitlines() if log.exists() else [])


@pytest.mark.parametrize("case", sorted(CASES))
def test_every_command_of_the_host_service_goes_through_the_gateway_script(host, core_as, tmp_path, case):
    words = CASES[case](host, core_as("agent"))
    r, calls = _gateway(tmp_path, words)
    assert r.returncode == 0 and "DIE" not in r.stderr and "WARN" not in r.stderr, (words, r.stdout + r.stderr)
    assert words[0] in BODIES, f"служба хоста зовёт не служебный вход: {words}"
    assert [c.rstrip() for c in calls] == [" ".join((BODIES[words[0]], *words[1:]))], (words, calls)


def test_the_far_sweep_names_the_far_limit_and_the_plain_one_does_not(host, core_as):
    """Уборка по дальнему пределу — тем же входом с `--far`; без него — прежние слова."""
    assert _run("prev_sweep", "none\n", far=True)(host, core_as("agent")) == ("__prev_data_sweep", "--far")
