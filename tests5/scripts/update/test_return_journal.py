"""awg-bot.sh: журнал возврата на прежнюю версию — подмена кода шагами, сигналы,
порядок конца (install/lib/prevreturn.sh, restore_prev_code в install/lib/update.sh).

Подмена кода — переименованиями: нынешнее уходит в `.drop-code` (`awg-bot.sh` и
`install` — последними, шаг `out`), прежнее приходит на место (они же — первыми, шаг
`code`); записанный шаг доводка не повторяет. От записи журнала до его снятия INT,
TERM, HUP и PIPE мимо. Конец: сброс на диск, снимок прочь, журнал — последним.

Цена ошибки: дерево кода из двух версий; хост без скрипта, который доводит; возврат,
прерванный Ctrl+C посреди; журнал, снятый раньше снимка, — следующий старт не знает,
что снимок уже лёг. Скрипт настоящий целиком; обрыв — `kill -9` подставной функцией.
"""
from __future__ import annotations

import pytest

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
