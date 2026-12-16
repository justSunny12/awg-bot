"""awg-bot.sh: журнал возврата на прежнюю версию — подмена кода шагами, сигналы,
порядок конца (install/lib/prevreturn.sh, restore_prev_code в install/lib/updpost.sh).

Подмена кода — переименованиями: нынешнее уходит в `.drop-code` (`install` — последним,
`awg-bot.sh` — копией, шаг `out`), прежнее приходит на место (скрипт поверх и `install` —
первыми, шаг `code`); записанный шаг доводка не повторяет. От записи журнала до его снятия INT,
TERM, HUP и PIPE мимо. Конец: сброс на диск, снимок прочь, журнал — последним.

Цена ошибки: дерево кода из двух версий; хост без скрипта, который доводит; возврат,
прерванный Ctrl+C посреди; журнал, снятый раньше снимка, — следующий старт не знает,
что снимок уже лёг. Скрипт настоящий целиком; обрыв — `kill -9` подставной функцией.
"""
from __future__ import annotations

import fcntl
import json
import os

import pytest

from tests5.scripts.update.test_return_no_gaps import _left
from tests5.scripts.update.test_return_settle import _cut, _start
from tests5.scripts.update.test_update_guard import _exe
from tests5.scripts.update.test_update_prev_data import _Cross

pytestmark = pytest.mark.unit


def _line(tmp_path) -> _Cross:
    """Обновление внутри линии совместимости: возврат без снимка."""
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    host.post_update()
    return host


def _hook(host, text: str) -> str:
    hook = host.tmp / "hook.sh"
    was = hook.read_text(encoding="utf-8")
    hook.write_text(was + text + "\n", encoding="utf-8")
    return was


def _killed(host, text: str, *args: str) -> None:
    was = _hook(host, text)
    r = host.run(*args)
    assert r.returncode == -9, r.stdout + r.stderr
    (host.tmp / "hook.sh").write_text(was, encoding="utf-8")


def _code_back(host) -> None:
    assert host.state()["code"] == host.before["code"], "дерево кода не равно прежнему"
    assert not (host.inst / ".drop-code").exists() and not (host.inst / ".prev-code").exists()
    assert not (host.rootdir / "prev-return").exists()


def test_cut_between_the_two_code_steps_ends_with_the_old_tree(tmp_path):
    host = _line(tmp_path)
    # первое переименование прежнего кода на место — шаг out уже записан
    _killed(host, 'mv() { if [[ "${2:-}" == "$INSTALL_DIR/.prev-code/awg-bot.sh" ]]; then kill -9 $$; fi; command mv "$@"; }',
            "__update_guard")
    assert "step out" in (host.rootdir / "prev-return").read_text(encoding="utf-8").splitlines()
    _start(host)
    _code_back(host)
    assert host.whose() == "old" and host.venv() == host.env_old


def test_cut_before_the_out_step_finishes_the_swap(tmp_path):
    host = _line(tmp_path)
    _killed(host, 'mv() { if [[ "${2:-}" == "$INSTALL_DIR/install" ]]; then kill -9 $$; fi; command mv "$@"; }',
            "__update_guard")
    assert (host.inst / ".drop-code" / "awgbot").is_dir(), "нынешнее не начало уходить"
    assert (host.inst / "awg-bot.sh").exists(), "скрипт ушёл раньше остального — доводить нечем"
    assert "step out" not in (host.rootdir / "prev-return").read_text(encoding="utf-8").splitlines()
    _start(host)
    _code_back(host)


def test_cut_after_the_code_before_the_units_brings_the_units_back(tmp_path):
    host = _line(tmp_path)
    assert host.unit.read_text(encoding="utf-8") != host.before["unit"].decode()
    _cut(host, "prev_units_restore", "__update_guard")
    _start(host)
    assert host.state()["unit"] == host.before["unit"] and "systemctl disable awg-core.service" in host.log()
    _code_back(host)


@pytest.mark.parametrize("sig", ["TERM", "HUP", "INT"])
def test_signals_after_the_journal_do_not_stop_the_return(tmp_path, sig):
    host = _line(tmp_path)
    # сброс на диск после строки шага — сигнал процессу посреди возврата, пока журнал лежит
    _exe(host.bin / "sync", f'#!/bin/sh\n[ -f "{host.rootdir}/prev-return" ] && kill -{sig} $PPID\nexit 0\n')
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_guard")
    assert r.returncode == 0, r.stdout + r.stderr
    _code_back(host)
    assert host.whose() == "old"


_HANGUP = r'''
    hangup() {
        printf '%s\n' cut >> "$CALLS"
        exec 1>&"$BROKEN_OUT" 2>&"$BROKEN_OUT"
        kill -HUP $$
        # самопроверка: после обрыва запись и в поток ошибок отказывает (внешней программой — встроенная
        # оставила бы текст в буфере bash 3.2, и он ушёл бы в следующую подстановку)
        if /bin/echo probe >&2; then printf '%s\n' stderr-open >> "$CALLS"; fi
    }
    eval "_was_parts_stop() $(declare -f parts_stop | tail -n +2)"
    eval "_was_prev_return_begin() $(declare -f prev_return_begin | tail -n +2)"
    eval "_was_parts_start() $(declare -f parts_start | tail -n +2)"
    parts_stop() {
        _was_parts_stop "$@"
        if [[ ( "$CUT" == stop || "$CUT" == warn ) && ! -f "$PREV_RETURN" ]]; then CUT=""; hangup; fi
    }
    prev_return_begin() {
        _was_prev_return_begin "$@"
        if [[ "$CUT" == data ]]; then CUT=""; hangup; fi
    }
    parts_start() {
        if [[ "$CUT" == start && ! -f "$PREV_RETURN" ]]; then CUT=""; hangup; fi
        _was_parts_start "$@"
    }
'''


def _hung(host, cut: str, *args: str, **kw):
    """Как при закрытии PTY: в точке `cut` — в вызове без своего перенаправления (останов частей, запись
    журнала, запуск частей) — записи и в вывод, и в поток ошибок дальше отказывают, оболочка получает HUP."""
    _hook(host, _HANGUP)
    host.calls.write_text("", encoding="utf-8")
    read_fd, write_fd = os.pipe()
    broken_out = fcntl.fcntl(write_fd, fcntl.F_DUPFD, 32)
    os.close(read_fd)
    os.close(write_fd)
    try:
        r = host.run(*args, env={"CUT": cut, "BROKEN_OUT": str(broken_out)}, pass_fds=(broken_out,), **kw)
    finally:
        os.close(broken_out)
    calls = host.log()
    assert "cut" in calls and "stderr-open" not in calls, calls
    return r


@pytest.mark.parametrize("cut", ["stop", "data", "start"])
def test_rollback_finishes_after_terminal_hangup(tmp_path, cut):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.1").sealed()
    # stop — части остановлены, журнала ещё нет; data — журнал только что записан; start — запуск частей
    # после снятия журнала
    r = _hung(host, cut, "rollback", typed="rollback")
    calls = host.log()
    assert not (host.rootdir / "prev-return").exists(), calls
    assert not host.snap.exists() and host.state() == host.before
    assert "systemctl start awg-agent" in calls and "systemctl start awg-bot" in calls
    assert r.returncode == 0, r.stdout + r.stderr


def test_a_warning_after_the_hangup_before_the_journal_cancels_the_rollback_and_starts_the_parts(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.1").sealed()
    # строка о связи со шлюзами — первая запись после обрыва, ещё до журнала
    _hook(host, 'prev_link_take() { PD_LINK=""; warn "DUMMY link"; return 0; }')
    r = _hung(host, "warn", "rollback", typed="rollback")
    calls = host.log()
    assert r.returncode != 0 and host.whose() == "new" and host.snap.exists(), calls
    assert not (host.rootdir / "prev-return").exists(), calls
    assert "systemctl start awg-agent" in calls and "systemctl start awg-bot" in calls, calls
    assert _left(host) == [], _left(host)


# ── одна ловушка с останова служб; --forget после слова ─────────────────────

def test_a_failure_in_the_stop_window_puts_the_stages_away_and_starts_the_parts(tmp_path):
    host = _Cross(tmp_path).sealed()
    _hook(host, "parts_down() { return 3; }")
    host.calls.write_text("", encoding="utf-8")
    r = host.run("rollback", typed="rollback")
    log = host.log()
    assert r.returncode == 3, r.stdout + r.stderr
    assert log.index("systemctl stop awg-core") < log.index("systemctl start awg-agent") \
        < log.index("systemctl start awg-bot"), log
    assert host.snap.exists() and host.whose() == "new" and _left(host) == [], _left(host)


def test_a_failure_before_the_journal_cancels_the_rollback_and_starts_the_parts(tmp_path):
    host = _Cross(tmp_path).sealed()
    _hook(host, "prev_link_take() { return 1; }")
    host.calls.write_text("", encoding="utf-8")
    r = host.run("rollback", typed="rollback")
    log = host.log()
    assert r.returncode == 1, r.stdout + r.stderr
    assert "systemctl start awg-agent" in log and "systemctl start awg-bot" in log, log
    assert host.snap.exists() and host.whose() == "new" and _left(host) == [], _left(host)
    assert not (host.rootdir / "prev-return").exists()


def test_an_interrupt_while_forget_drops_the_snapshot_does_not_stop_it_halfway(tmp_path):
    host = _Cross(tmp_path).sealed()
    _hook(host, "prev_data_stages_gone() { kill -INT $$; }")       # посреди снятия снимка
    r = host.run("rollback", "--forget", typed="forget")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not host.snap.exists()


@pytest.mark.parametrize("args", [("rollback",), ("rollback", "--forget")])
def test_a_repeated_rollback_starts_the_parts_after_terminal_hangup(tmp_path, args):
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    _cut(host, "prev_host_put", "__update_guard")        # возврат оборван посреди — журнал лежит
    # человек довершает его командой; терминал закрылся после снятия журнала, до запуска частей
    r = _hung(host, "start", *args, typed=args[-1].lstrip("-"))
    calls = host.log()
    assert not (host.rootdir / "prev-return").exists() and not host.snap.exists(), calls
    assert "systemctl start awg-agent" in calls and "systemctl start awg-bot" in calls, calls
    assert r.returncode == 0, r.stdout + r.stderr


def test_ctrl_c_works_again_at_the_question_after_a_partial_settle(tmp_path):
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    _cut(host, "prev_host_put", "__update_guard")
    # доводка легла не вся — снимок остаётся, --forget идёт дальше к вопросу; Ctrl-C на нём обрывает её
    _hook(host, 'prev_host_put() { return 1; }\nread() { kill -INT $$; builtin read "$@"; }')
    host.calls.write_text("", encoding="utf-8")
    r = host.run("rollback", "--forget", typed="forget")
    assert host.snap.exists() and not (host.rootdir / "prev-return").exists(), host.log()
    assert r.returncode == -2, r.stdout + r.stderr


def test_sync_comes_before_the_snapshot_goes_and_the_journal_goes_last(tmp_path):
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    _exe(host.bin / "sync", '#!/bin/sh\necho sync >> "$CALLS"\nexit 0\n')
    _exe(host.bin / "rm", '#!/bin/sh\nfor a in "$@"; do case "$a" in */.prev-data|*/prev-return) '
                          'echo "rm ${a##*/}" >> "$CALLS" ;; esac; done\nexec /bin/rm "$@"\n')
    host.guard()
    log = host.log()
    assert "rm .prev-data" in log and "rm prev-return" in log, log
    snap, journal = log.index("rm .prev-data"), len(log) - 1 - log[::-1].index("rm prev-return")
    assert "sync" in log[:snap], "снимок снят до сброса на диск"
    assert snap < journal and not [c for c in log[:snap] if c == "rm prev-return"], log
    assert host.state() == host.before


def test_without_a_journal_the_start_does_nothing_more(tmp_path):
    host = _line(tmp_path)
    (host.rootdir / "update-running").unlink(missing_ok=True)
    was = _hook(host, "prev_return_settle_start() { :; }")
    _start(host, TIMER_RC="0")
    before = host.calls.read_text(encoding="utf-8")
    (host.tmp / "hook.sh").write_text(was, encoding="utf-8")
    _start(host, TIMER_RC="0")
    assert host.calls.read_text(encoding="utf-8") == before


# ── журнал не тот, снимок не тот, замок занят ───────────────────────────────

def _journal(host, **over: str) -> None:
    head = {"WHO": "guard", "VERSION": host.new, "PREV": host.prev, "CODE": str(host.inst / ".prev-code"),
            "ENV": str(host.env_old), "DATA": "0", "HOW": "pending", "MIN": "10", **over}
    (host.rootdir / "prev-return").write_text("".join(f"{k}={v}\n" for k, v in head.items()), encoding="utf-8")


@pytest.mark.parametrize("over", ["code", "env", "foreign"])
def test_a_journal_not_of_this_install_goes_and_nothing_is_touched(tmp_path, over):
    host = _line(tmp_path)
    outside = tmp_path / "outside"; outside.mkdir()
    _journal(host, **{"code": {"CODE": str(outside)}, "env": {"ENV": str(outside)},
                      "foreign": {"VERSION": "9.9.9", "PREV": "9.9.8"}}[over])
    code = host.state()["code"]
    _start(host, TIMER_RC="0")
    assert not (host.rootdir / "prev-return").exists()
    assert host.whose() == "new" and host.state()["code"] == code and (host.inst / ".prev-code" / "awg-bot.sh").exists()
    assert not [c for c in host.log() if c.startswith(("systemctl stop", "systemctl start"))], host.log()


def test_a_spoiled_snapshot_in_the_settle_leaves_the_data_and_the_snapshot(tmp_path):
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    _cut(host, "prev_host_put", "__update_guard")
    (host.snap / "db" / "bot.db").write_bytes(b"DUMMY spoiled")
    db = host.state()["db"]
    _start(host)
    assert host.state()["db"] == db, "данные тронуты по снимку, который не сошёлся"
    assert host.snap.exists() and not (host.rootdir / "prev-return").exists()
    started = [c for c in host.log() if c.startswith("systemctl start") and "--no-block" in c]
    assert any("awg-agent" in c for c in started), host.log()


def test_a_busy_install_lock_keeps_the_journal_for_the_next_start(tmp_path):
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    _cut(host, "prev_host_put", "__update_guard")
    _exe(host.bin / "flock", '#!/bin/sh\necho "flock $*" >> "$CALLS"\nexit 1\n')
    host.calls.write_text("", encoding="utf-8")
    assert host.run("__update_guard", "--start").returncode != 0
    assert "flock -w 30 9" in host.log(), "доводка не ждала замка"
    assert (host.rootdir / "prev-return").exists() and host.snap.exists()


def test_the_settle_at_start_stops_running_parts_before_touching_anything(tmp_path):
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    _cut(host, "prev_host_put", "__update_guard")
    for down in tmp_path.glob("calls.log.down.*"):
        down.unlink()                                  # агент и бот поднялись сами, пока служба хоста стояла
    _start(host, AGENT_RC="0")
    log = host.log()
    assert log.index("systemctl stop awg-bot") < log.index("systemctl daemon-reload"), log


# ── исход «легли не все»; метка отката ──────────────────────────────────────

def test_a_partial_return_leaves_no_journal_and_the_next_start_keeps_new_bytes(tmp_path):
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    _hook(host, "prev_host_put() { return 1; }")
    host.guard()
    assert not (host.rootdir / "prev-return").exists() and host.snap.exists()
    (host.data / "bot.db").write_bytes(b"DUMMY written after the return")
    _start(host)
    assert (host.data / "bot.db").read_bytes() == b"DUMMY written after the return"


@pytest.mark.parametrize("at", ["agent_mark_put", "venv_prune"])
def test_the_guard_mark_is_there_once_after_the_settle(tmp_path, at):
    host = _line(tmp_path)
    _cut(host, at, "__update_guard")
    mark = host.data / "update-rolled-back"
    was = mark.read_bytes() if mark.exists() else None
    _start(host)
    assert mark.exists() and json.loads(mark.read_text(encoding="utf-8"))["minutes"] > 0
    if was is not None:
        assert mark.read_bytes() == was, "метка отката записана второй раз"


# ── нынешний код не ушёл с места целиком: прочие виды — как любой отказ подмены ──

_OUT_FAILS = ('mv() { if [[ "${2:-}" == "$INSTALL_DIR/awgbot" && "${3:-}" == "$INSTALL_DIR/.drop-code/" ]]; then '
              'return 1; fi; command mv "$@"; }')


@pytest.mark.parametrize("who", ["guard", "rollback"])
def test_a_step_out_that_does_not_finish_in_other_returns_drops_the_journal_and_keeps_the_current_code(tmp_path, who):
    """Правило «план остаётся, пока прежний код не встал» — только у плана обновления: возврат сторожем и
    `rollback` с тем же отказом снимают журнал первым проходом, нынешний код — на месте, части — на нём."""
    host = _line(tmp_path) if who == "guard" else _Cross(tmp_path).sealed()
    was = _hook(host, _OUT_FAILS)
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_guard") if who == "guard" else host.run("rollback", typed="rollback")
    (host.tmp / "hook.sh").write_text(was, encoding="utf-8")
    calls = host.log()
    assert host.whose() == "new" and not (host.inst / ".drop-code").exists(), r.stdout + r.stderr
    assert not (host.rootdir / "prev-return").exists() and not (host.rootdir / "prev-return.run").exists(), calls
    assert "systemctl start awg-agent" in calls and "systemctl start awg-bot" in calls, calls
