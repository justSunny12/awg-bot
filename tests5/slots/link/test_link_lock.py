"""Чтения линка (`link`, `links`) не ждут замка переходов: память «пинг недавно не ответил» — под малым замком.

Цена ошибки: пока идёт выдача команды, снятие слота, шаг смены ключей или повтор возврата линка (скрипт до 110 с под
замком переходов), карточка шлюза и перечень шлюзов висят.
"""
from __future__ import annotations

import threading

from awgbot.core.link.model import SlotPing


def test_reading_the_links_does_not_wait_for_a_transition(w):
    w.usable_slot(1)
    w.usable_slot(2)
    w.host_answer("link.slot_ping", SlotPing(ms=None))
    with w.admin_acts():
        assert w.slots.ping(2) is None
    live = w.built.api._ctx.live
    held, release, done = threading.Event(), threading.Event(), threading.Event()
    got: dict[str, object] = {}

    def holder() -> None:
        with live.lock:                                 # шаг службы хоста под замком переходов
            held.set()
            release.wait(30)

    def reader() -> None:
        got["one"] = w.slots.link(2).ping_failed
        got["all"] = [x.ping_failed for x in w.slots.links()]
        done.set()

    t = threading.Thread(target=holder, daemon=True)
    t.start()
    assert held.wait(10)
    r = threading.Thread(target=reader, daemon=True)
    r.start()
    try:
        assert done.wait(10), "чтение линка ждёт замок переходов"
    finally:
        release.set()
        t.join(10)
        r.join(10)
    assert got == {"one": True, "all": [False, True]}
