"""Сторона лидера сервера: побудка по сроку и проба идут под замком входов, чтение срока — мимо него."""
from __future__ import annotations

from ._make import make


class _Spy:
    """Замок входов со счётом обращений."""

    def __init__(self, lock) -> None:
        self.lock = lock
        self.asked = 0

    def __enter__(self) -> "_Spy":
        self.asked += 1
        self.lock.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.lock.release()


def test_the_deadline_wake_and_the_probe_go_under_the_entry_lock(tmp_path):
    """Цена ошибки: побудка по сроку и проба меняют машину и строку вперемешку с тактом."""
    rig = make(tmp_path).lead()
    spy = _Spy(rig.side._order)
    rig.side._order = spy
    rig.side.due()
    assert spy.asked == 1
    assert rig.see("a1") != [None] and spy.asked == 2
    rig.side.wait_s()
    assert spy.asked == 2, "чтение срока замка входов не берёт"
