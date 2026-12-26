"""Решение «закрыть или открыть адрес» — под замком процесса, по записанному на момент правки списка.

Гонка закрывается ожиданием факта: первый вошедший к замку списка ждёт отмашки, не взяв замка, — второй поток
тем временем ставит причину и сам правит список.

Цена ошибки: снятие причины, решившее «открыть» до замка, отдаёт список после потока, поставившего новую
причину, — адрес открыт при записанной причине до ближайшей сверки (период монитора).
"""
from __future__ import annotations

import threading
from typing import Any

from ..devices._race import run


class FirstWaits:
    """Замок списка, у которого первый вошедший ждёт `go`, ещё не взяв настоящего замка; остальные идут сразу."""

    def __init__(self, real: Any) -> None:
        self._real = real
        self._guard = threading.Lock()
        self._first = True
        self.entered, self.go = threading.Event(), threading.Event()

    def __enter__(self) -> FirstWaits:
        with self._guard:
            first, self._first = self._first, False
        if first:
            self.entered.set()
            assert self.go.wait(10), "придержанный вход к замку не отпущен"
        self._real.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self._real.release()


def test_a_lift_waiting_for_the_lock_does_not_open_an_address_closed_meanwhile(w):
    p = w.user(700)
    d = w.dev(p)
    w.blocks.device_put(d, "user", True)
    gate = w.blocks._core.gate
    spy = FirstWaits(gate._lock)
    gate._lock = spy
    out, done = run(lambda: w.blocks.device_put(d, "user", False))
    assert spy.entered.wait(10), "снятие причины не дошло до замка списка"
    w.blocks.device_put(d, "admin_notified", True)        # вторая причина легла и список поправлен, пока первый ждёт
    spy.go.set()
    assert done.wait(10) and "err" not in out
    assert w.reasons(d) == ["admin_notified"]
    assert w.addr(d) in w.closed(), "адрес открыт при записанной причине"


def test_a_lift_alone_still_opens_the_address(w):
    p = w.user(700)
    d = w.dev(p)
    w.blocks.device_put(d, "user", True)
    assert w.addr(d) in w.closed()
    w.blocks.device_put(d, "user", False)
    assert w.closed() == set()


def test_a_sync_waiting_for_the_lock_does_not_open_an_address_closed_meanwhile(w):
    """Сверка решает по базе, прочитанной под замком: причина легла, пока она ждала, — адрес остаётся закрытым."""
    p = w.user(700)
    d = w.dev(p)
    gate = w.blocks._core.gate
    spy = FirstWaits(gate._lock)
    gate._lock = spy
    out, done = run(lambda: w.blocks.sync(prune=True))
    assert spy.entered.wait(10), "сверка не дошла до замка списка"
    w.blocks.device_put(d, "user", True)
    spy.go.set()
    assert done.wait(10) and "err" not in out
    assert w.addr(d) in w.closed(), "сверка открыла адрес при записанной причине"
