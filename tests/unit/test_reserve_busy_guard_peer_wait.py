"""Сторож `reserve_busy_guard` (install/lib/update.sh) и ожидание состояния второго сервера
(tools/rsvbusy.py): строка «не получено за срок» — человеку в терминал и в системный журнал (решение
принято без состояния второй стороны); `nowait` доходит до инструмента флагом `--no-wait`, и
`awg-bot rollback --force` им пользуется, а обычный откат — нет.

Фрагмент гоняется настоящим bash, bot_tool и logger — функциями-подделками; откат — настоящим
скриптом (обвязка test_rollback_reserve).

Цена ошибки: откат по своим данным без состояния второго сервера не оставляет следа в журнале —
потом не узнать, почему сторож пропустил; `--force` ждёт 20 с слова, которое ничего не решает.
"""
from __future__ import annotations

import os
import subprocess

import pytest

from tests.unit.test_reserve_busy_guard_stderr import _MKTEMP
from tests.unit.test_reserve_fixes_shell import UPDATE, _func
from tests.unit.test_rollback_reserve import GUEST, _Paired

pytestmark = pytest.mark.unit

_LINE = "состояние второго сервера не получено за 20 с — проверяю по своим данным"


def _guard(tmp_path, tool: str, *guard_args: str) -> tuple[subprocess.CompletedProcess, str, str]:
    tmp = tmp_path / "tmp"
    tmp.mkdir(exist_ok=True)
    argv, journal = tmp_path / "argv", tmp_path / "journal"
    lines = ["set -euo pipefail", "die() { echo \"DIE: $*\"; exit 1; }",
             f'bot_tool() {{ printf "%s\\n" "$@" > "{argv}"; {tool}; }}',
             f'logger() {{ printf "%s\\n" "$*" >> "{journal}"; }}',
             _MKTEMP, _func(UPDATE, "reserve_busy_guard"),
             "reserve_busy_guard " + " ".join(f'"{a}"' for a in guard_args),
             'echo "kind=$RSV_BUSY_KIND why=$RSV_BUSY_WHY"', "echo continued"]
    env = dict(os.environ, TMPDIR=str(tmp))
    r = subprocess.run(["bash", "-c", "\n".join(lines)], capture_output=True, text=True, env=env, timeout=10)
    read = (lambda p: p.read_text(encoding="utf-8") if p.exists() else "")
    return r, read(argv), read(journal)


def test_the_line_of_no_peer_state_goes_to_the_terminal_and_the_journal(tmp_path):
    r, _argv, journal = _guard(tmp_path, f'echo "{_LINE}" >&2; return 0', "откат", "ask")
    assert r.returncode == 0 and "continued" in r.stdout, r.stdout + r.stderr
    assert _LINE in r.stderr, r.stderr
    assert journal == f"-t awg-bot {_LINE}\n", journal


def test_the_line_goes_to_the_journal_with_a_refusal_too(tmp_path):
    r, _argv, journal = _guard(tmp_path, f'echo "{_LINE}" >&2; echo away; echo "занят"; return 3', "откат", "ask")
    assert "kind=away why=занят" in r.stdout, r.stdout
    assert journal == f"-t awg-bot {_LINE}\n", journal


def test_other_lines_of_the_tool_stay_out_of_the_journal(tmp_path):
    r, _argv, journal = _guard(tmp_path, 'echo "резерв: база не прочитана (DUMMY) — проверку резерва пропускаю" >&2; '
                                         'return 0', "обновление")
    assert r.returncode == 0 and "база не прочитана" in r.stderr, r.stderr
    assert journal == "", journal


@pytest.mark.parametrize("args, want", [
    (("откат", "ask", "nowait"), ["tools.rsvbusy", "откат", "--kind", "--no-wait"]),
    (("откат", "ask"), ["tools.rsvbusy", "откат", "--kind"]),
    (("обновление",), ["tools.rsvbusy", "обновление"]),
])
def test_nowait_reaches_the_tool_as_a_flag(tmp_path, args, want):
    r, argv, _journal = _guard(tmp_path, "return 0", *args)
    assert r.returncode == 0, r.stdout + r.stderr
    assert argv.splitlines() == want, argv


def test_rollback_force_does_not_wait_and_a_plain_rollback_does(tmp_path):
    p = _Paired(tmp_path)
    r = p.run("--force", typed="rollback\nforce rollback", kind="guest", why=GUEST)
    assert r.returncode == 0, r.stdout + r.stderr
    assert p.asked()[0] == "tools.rsvbusy откат --kind --no-wait", p.asked()
    (tmp_path / "plain").mkdir()
    q = _Paired(tmp_path / "plain")
    q.run(typed="rollback", kind="guest", why=GUEST)
    assert q.asked() == ["tools.rsvbusy откат --kind"], q.asked()
