"""Ход восстановления в терминале: `awg-bot restore <файл>` после запуска юнита службой хоста.

Свойства: агент или служба хоста отказали — код инструмента терминала, журнал юнита не ведётся; имя юнита не
по форме после удачного запуска — итог не узнать (4), журнал не ведётся; журнал юнита показывается, пока юнит работает; итог — по строке сценария этого же запуска
юнита (имя юнита со случайным хвостом): удача — 0, отказ — 1, строки нет или она от другого юнита — 4 с советом
смотреть журнал этого юнита; Ctrl+C прерывает только показ — код 4, юнит не останавливается; в показе — только
потоки самого сценария, без строк сессий PAM.
"""
from __future__ import annotations

import os
import signal

import pytest

from tests5.scripts.restore._stand import UNIT, Stand

pytestmark = pytest.mark.unit



@pytest.fixture()
def st(tmp_path):
    return Stand(tmp_path)


def _follow(st: Stand, *, tool_rc: int = 0, unit: str = UNIT, result: str | None = None, interrupt: bool = False):
    if result is not None:
        (st.core_state / "restore-result").write_text(result, encoding="utf-8")
    # юнит работает, пока показ журнала не начался: выход юнита и Ctrl+C — событием, а не сроком. Первая пауза
    # цикла показа ждёт, пока показ журнала начнётся (канал `started`: показ пишет в него после своих строк), и
    # только тогда юнит выходит или приходит INT; вторая пауза после INT — ловушка не сработала: провал сразу,
    # а не круги цикла до срока прогона
    os.mkfifo(st.t / "started")
    live = "echo active" if interrupt else 'if [[ -e "$T/journal-started" ]]; then echo inactive; else echo active; fi'
    after = 'kill "$jp"; echo "DUMMY trap INT did not fire" >&2; exit 98' if interrupt else ":"
    extra = "\n".join([
        f'cli_tool() {{ J "cli_tool $*"; [[ {tool_rc} -eq 0 ]] && echo "{unit}"; return {tool_rc}; }}',
        'systemctl() { J "systemctl $*"; case "$*" in',
        f'  "show -p ActiveState --value "*) {live} ;;',
        '  esac; }',
        # строки сессий PAM (runuser в действиях частей) — в журнале юнита, но не в потоках сценария
        'journalctl() { J "journalctl $*"; [[ " $* " == *" _TRANSPORT=stdout "* ]] || '
        'echo "pam_unix(runuser:session): session opened for user DUMMY"; echo "DUMMY journal line"; '
        'touch "$T/journal-started"; echo > "$T/started"; exec sleep 30; }',
        'sleep() { if [[ -e "$T/slept" ]]; then ' + after + '; return 0; fi; : > "$T/slept"; '
        'read -r _ < "$T/started" || true; ' + ('kill -INT $$; ' if interrupt else '') + '}',
    ])
    return st.run(extra=extra, call='cmd_restore_follow "/root/DUMMY.awgbk"')


@pytest.mark.parametrize("result, rc", [(f"{UNIT} ok\n", 0), (f"{UNIT} decrypt\n", 1),
                                        ("awg-bot-restore-0f0f ok\n", 4), (None, 4)])
def test_the_result_is_read_for_this_very_run_of_the_unit(st, result, rc):
    r = _follow(st, result=result)
    if rc == 4:
        assert f"journalctl -u {UNIT} -o cat" in r.stderr, "итог не узнать — а журнала этого юнита не названо"
    assert r.returncode == rc, r.stdout + r.stderr
    assert "cli_tool restore /root/DUMMY.awgbk" in st.calls
    assert f"journalctl -f _SYSTEMD_UNIT={UNIT}.service _TRANSPORT=stdout -o cat" in st.calls
    assert "DUMMY journal line" in r.stdout, "журнал юнита не показан"
    assert "pam_unix" not in r.stdout, "в показе хода — строки сессий PAM"
    assert not [c for c in st.calls if c.startswith("systemctl stop")], st.calls


@pytest.mark.parametrize("tool_rc", [1, 3])
def test_a_refusal_of_the_terminal_tool_is_its_code_and_nothing_is_followed(st, tool_rc):
    r = _follow(st, tool_rc=tool_rc, result=f"{UNIT} ok\n")
    assert r.returncode == tool_rc
    assert not [c for c in st.calls if c.startswith(("journalctl", "systemctl"))], st.calls


def test_a_unit_name_out_of_form_is_an_unknown_result_before_following(st):
    r = _follow(st, unit="awg-core; DUMMY", result=f"{UNIT} ok\n")
    assert r.returncode == 4
    assert not [c for c in st.calls if c.startswith(("journalctl", "systemctl"))], st.calls


def test_ctrl_c_stops_only_the_display(st):
    r = _follow(st, interrupt=True, result=f"{UNIT} ok\n")
    assert r.returncode == 4, r.stdout + r.stderr
    assert (st.t / "journal-started").exists()
    assert not [c for c in st.calls if c.startswith(("systemctl stop", "systemctl kill"))], st.calls
    assert r.stdout.count(f"journalctl -fu {UNIT}") >= 2, "после прерывания не сказано, как смотреть ход дальше"


def test_ctrl_c_is_caught_even_when_the_tests_run_with_int_ignored(st):
    """Тесты, запущенные фоном (`&`) из неинтерактивной оболочки, получают INT игнорируемым и передали бы это
    сценарию — его ловушка не встала бы, и прерывание показа не проверялось бы вовсе."""
    kept = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        r = _follow(st, interrupt=True, result=f"{UNIT} ok\n")
    finally:
        signal.signal(signal.SIGINT, kept)
    assert r.returncode == 4, r.stdout + r.stderr
