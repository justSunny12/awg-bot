"""Библиотека inotify у ожидания правки (`core/os/watch.py`): открывается один раз на процесс и без
запуска программ.

Цена ошибки: длинное чтение «жди правки конфига» агент зовёт циклом на каждый интерфейс, и поиск
библиотеки на каждое ожидание — запуск программы раз в несколько секунд круглосуточно; запомненный
разовый отказ — сверка отметок вместо событий ядра до перезапуска службы хоста.
"""
from __future__ import annotations

import ctypes
import sys
import threading

import pytest

from awgbot.core.iface.revs import Revs
from awgbot.core.os import watch

IFACE = "awg0"
WAITS = 10

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="наблюдение ядром есть только на Linux")

# крюк аудита не снимается до конца процесса — поэтому он один и пишет только в открытый журнал
_journal: list[tuple[str, str]] | None = None
_owner = 0
_hooked = False


def _hook(event: str, args: tuple) -> None:
    if _journal is not None and event in ("subprocess.Popen", "ctypes.dlopen") and threading.get_ident() == _owner:
        _journal.append((event, repr(args[0])))


@pytest.fixture
def journal():
    """Запуски программ и открытия библиотек этим потоком — событиями самого интерпретатора."""
    global _journal, _owner, _hooked
    if not _hooked:
        sys.addaudithook(_hook)
        _hooked = True
    _owner = threading.get_ident()
    _journal = got = []
    yield got
    _journal = None


@pytest.fixture
def fresh(monkeypatch):
    """Процесс, в котором библиотеку ещё не открывали."""
    monkeypatch.setattr(watch, "_lib", None, raising=False)


def _revs(tmp_path) -> Revs:
    conf = tmp_path / f"{IFACE}.conf"
    conf.write_bytes(b"[Interface]\n")
    return Revs(lambda _iface: conf.read_bytes(), str(tmp_path))


def _edit_seen(folder) -> tuple[bool, bool]:
    """(правка замечена, наблюдение — событием ядра)."""
    with watch.Watch(str(folder)) as w:
        (folder / "edited.conf").write_bytes(b"x")
        return w.wait(5), w._fd is not None


def test_ten_waits_open_the_library_once_and_start_no_program(tmp_path, fresh, journal):
    revs = _revs(tmp_path)
    rev = None
    for _ in range(WAITS):
        rev = revs.wait(IFACE, rev, 0).rev
    programs = [what for event, what in journal if event == "subprocess.Popen"]
    opened = [what for event, what in journal if event == "ctypes.dlopen"]
    assert programs == [], f"ожидание правки запустило программы: {len(programs)}, первая {programs[0]}"
    assert len(opened) == 1, f"библиотека открыта {len(opened)} раз за {WAITS} ожиданий"


def test_the_library_found_without_a_search_watches_by_kernel_events(tmp_path, fresh):
    assert _edit_seen(tmp_path) == (True, True)


def test_a_library_that_did_not_open_leaves_the_stamps_and_is_asked_again(tmp_path, fresh, monkeypatch):
    def refuse(*_a, **_kw):
        raise OSError("cannot open shared object file")
    with monkeypatch.context() as m:
        m.setattr(ctypes, "CDLL", refuse)
        assert _edit_seen(tmp_path) == (True, False), "без библиотеки правка видна сверкой отметок"
    (tmp_path / "edited.conf").unlink()
    assert _edit_seen(tmp_path) == (True, True), "разовый отказ запомнен: наблюдение не вернулось к событиям ядра"
