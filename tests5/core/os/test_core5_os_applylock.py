"""Замок обвязки шлюза (`core/os/applylock.py`): транзакция аплинка (`hold`/`release`), короткая
правка строк юнита (`brief`) и прогон скрипта вне транзакции (`alone`) над одним flock.

Цена ошибки: короткая правка, простоявшая за ожиданием транзакции дольше своего срока, —
ответ агенту уходит после срока его вызова, и исход правки юнита неизвестен; прогон скрипта
под замком транзакции — конфиг линка переподнимает линк посреди пробы аплинка; правка юнита,
отказанная, когда транзакция уже держит замок, — агент не может вернуть строки юнита между
шагами транзакции.
"""
from __future__ import annotations

import fcntl
import os
import threading
import time

import pytest

from awgbot.core.os.applylock import ApplyLock
from awgbot.proto.errors import ApiError

LIMIT_S = 20.0                       # потолок ожидания события в тесте


class _Clock:
    """Монотонные часы замка; считает, сколько раз их спросил названный поток: ждущий flock
    спрашивает их на каждом круге — так тест видит, что поток уже ждёт, а не только начал."""

    def __init__(self) -> None:
        self.watch: threading.Thread | None = None
        self.calls = 0
        self.changed = threading.Condition()

    def __call__(self) -> float:
        if threading.current_thread() is self.watch:
            with self.changed:
                self.calls += 1
                self.changed.notify_all()
        return time.monotonic()

    def waits(self, at_least: int = 4) -> None:
        with self.changed:
            assert self.changed.wait_for(lambda: self.calls >= at_least, timeout=LIMIT_S), "поток не ждёт flock"


@pytest.fixture()
def path(tmp_path):
    return str(tmp_path / "awg-gw-apply.lock")


@pytest.fixture()
def foreign(path):
    """Чужой прогон (юнит обвязки) держит flock; `release()` — отпустить."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)

    class Holder:
        def release(self) -> None:
            nonlocal fd
            if fd >= 0:
                os.close(fd)
                fd = -1
    holder = Holder()
    yield holder
    holder.release()


def _hold_in_thread(lock, clock, wait):
    box: dict[str, object] = {}

    def run():
        try:
            lock.hold(wait)
            box["held"] = True
        except ApiError as e:
            box["err"] = e
    t = threading.Thread(target=run, daemon=True)
    clock.watch = t
    t.start()
    return t, box


def test_a_brief_edit_waits_no_longer_than_its_own_term_while_a_transaction_waits_for_the_lock(path, foreign):
    clock = _Clock()
    lock = ApplyLock(path, clock=clock)
    hold, box = _hold_in_thread(lock, clock, wait=LIMIT_S)
    clock.waits()                                     # транзакция ждёт flock чужого прогона
    with pytest.raises(ApiError) as e:
        with lock.brief(0.2):
            pytest.fail("правка юнита прошла мимо чужого прогона")
    assert (e.value.name, e.value.data.get("why")) == ("busy", "script"), e.value
    assert hold.is_alive() and not box, "правка дождалась конца ожидания транзакции, а не своего срока"
    foreign.release()
    hold.join(LIMIT_S)
    assert box == {"held": True} and lock.held
    assert lock.release() is True


def test_a_brief_edit_that_waits_while_the_transaction_takes_the_lock_goes_under_it(path, foreign):
    clock = _Clock()
    lock = ApplyLock(path, clock=clock)
    hold, box = _hold_in_thread(lock, clock, wait=LIMIT_S)
    clock.waits()
    done = threading.Event()

    def edit():
        with lock.brief(LIMIT_S):
            done.set()
    t = threading.Thread(target=edit, daemon=True)
    t.start()
    foreign.release()                                 # flock берёт транзакция или правка — правка не отказана
    t.join(LIMIT_S)
    hold.join(LIMIT_S)
    assert done.is_set(), "правка юнита не прошла, когда замок взяла своя транзакция"
    assert box == {"held": True}
    assert lock.release() is True


def test_a_script_run_does_not_go_under_the_transaction_and_waits_for_its_end(path):
    clock = _Clock()
    lock = ApplyLock(path, clock=clock)
    lock.hold(1.0)
    with pytest.raises(ApiError) as e:
        with lock.alone(0.2):
            pytest.fail("прогон скрипта пошёл под замком транзакции")
    assert (e.value.name, e.value.data.get("why")) == ("busy", "script"), e.value
    ran = threading.Event()

    def run():
        with lock.alone(LIMIT_S):
            ran.set()
    t = threading.Thread(target=run, daemon=True)
    clock.watch = t
    t.start()
    clock.waits()                                     # прогон ждёт flock транзакции
    assert not ran.is_set(), "прогон пошёл под замком транзакции"
    assert lock.release() is True
    t.join(LIMIT_S)
    assert ran.is_set(), "прогон не пошёл после конца транзакции"
    lock.hold(1.0)                                    # прогон кончился — его flock отпущен
    assert lock.release() is True


def test_a_brief_after_release_waits_for_the_one_inside_and_then_goes_under_the_next_hold(path, monkeypatch):
    """Замок, отпущенный транзакцией, доживает у короткой правки A: правка B его не занимает, пока A
    не вышла (иначе новые правки держали бы его без конца), а ждущий `hold` берёт его после A — B
    flock не перехватывает и идёт уже под новой транзакцией."""
    from awgbot.core.os import applylock

    lock = ApplyLock(path)
    real_sleep = time.sleep
    order: list[str] = []
    moved, a_in, a_go, b_go, h_done = (threading.Event() for _ in range(5))
    box: dict[str, object] = {}

    def sleep(seconds: float) -> None:            # круг ожидания flock у B — событием, а не временем
        if threading.current_thread() is box.get("b"):
            order.append("waits")
            moved.set()
            assert b_go.wait(LIMIT_S)
            return
        real_sleep(seconds)
    monkeypatch.setattr(applylock.time, "sleep", sleep)

    def brief_a() -> None:
        with lock.brief(LIMIT_S):
            a_in.set()
            assert a_go.wait(LIMIT_S)

    def brief_b() -> None:
        with lock.brief(LIMIT_S):
            box["under_txn"] = lock.held
            order.append("in")
            moved.set()

    def hold() -> None:
        try:
            lock.hold(LIMIT_S)
        except ApiError as e:
            box["err"] = e
        h_done.set()

    lock.hold(LIMIT_S)
    a = threading.Thread(target=brief_a, daemon=True)
    a.start()
    assert a_in.wait(LIMIT_S)
    assert lock.release() is True                 # A ещё внутри: замок доживает у неё
    b = threading.Thread(target=brief_b, daemon=True)
    box["b"] = b
    b.start()
    assert moved.wait(LIMIT_S)
    assert order[0] == "waits", "правка заняла замок, отпущенный транзакцией"
    h = threading.Thread(target=hold, daemon=True)
    h.start()
    a_go.set()
    a.join(LIMIT_S)
    assert h_done.wait(LIMIT_S) and "err" not in box, "ждущая транзакция не взяла замок после A"
    assert lock.held and order == ["waits"]
    b_go.set()
    b.join(LIMIT_S)
    assert order == ["waits", "in"] and box["under_txn"] is True, "правка B перехватила flock"
    assert lock.release() is True
