"""Нити зондов слотов (`routing/_crew.py`): одни на жизнь процесса, замеры — разом, остановка их не ждёт дольше замера.

Цена ошибки: нити на каждый ход открывают базу тысячи раз в сутки ради одной строки; замеры по очереди растягивают ход
на сумму сроков молчащих слотов; ход, ушедший раньше своих замеров, оставляет их писать в память следующего;
простаивающие нити держат выход процесса до его предела; ход на остановке, не сумевший померить, принимает слоты за
молчащие.
"""
from __future__ import annotations

import sqlite3
import threading
from typing import Any

import pytest

from awgbot.agent import main as agent_main
from awgbot.agent.kernel.wiring import Halt
from awgbot.agent.routing._crew import Crew
from awgbot.agent.slots.model import SLOTS_MAX

from ._make import ON, World, slot
from ._run import tick

LIMIT_S = 10.0                           # предел ожидания события, которое обязано прийти
TURNS = 3 * SLOTS_MAX


class _World(World):
    """Стенд, где линк слота читает строку базы в нити зонда, как настоящие слоты, и видна остановка сборки."""

    def base(self, name: str) -> Any:
        got = super().base(name)
        if name == "routing":
            self.halt = got.halt
        return got

    def _link_state(self, slot: int) -> Any:
        self.kernel.conn().execute("SELECT 1 FROM sqlite_master").fetchone()
        return super()._link_state(slot)


@pytest.fixture
def two(tmp_path) -> _World:
    w = _World(tmp_path, settings=dict(ON), slots=[slot(1), slot(2)])
    w.route.alive = {1, 2}
    w.admin(1)
    w.run_start()
    return w


def test_the_turns_do_not_open_the_base_again(two, monkeypatch):
    opened: list[str] = []
    real = sqlite3.connect

    def connect(*a: Any, **kw: Any) -> Any:
        opened.append(threading.current_thread().name)
        return real(*a, **kw)
    monkeypatch.setattr(sqlite3, "connect", connect)
    tick(two, TURNS)
    assert opened, "нити зондов базу не читали — проверять нечего"
    # нить прошлого хода могла не успеть освободиться к раздаче следующего — тогда рядом встаёт новая, но не сверх предела
    assert len(opened) <= SLOTS_MAX, f"за {TURNS} ходов база открыта {len(opened)} раз"


def test_an_idle_thread_does_not_hold_the_journal(two):
    """Соединение простаивающей нити живёт между ходами: незакрытое чтение на нём не дало бы журналу начаться заново."""
    tick(two, 2)
    busy, _log, _done = two.kernel.conn().execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    assert not busy


def test_every_slot_is_measured_at_once():
    crew = Crew(Halt())
    for _ in range(2):
        meet = threading.Barrier(SLOTS_MAX)
        got = crew.each({n: lambda: meet.wait(LIMIT_S) for n in range(SLOTS_MAX, 0, -1)})
        assert list(got) == list(range(SLOTS_MAX, 0, -1)) and sorted(got.values()) == list(range(SLOTS_MAX))


def test_a_failed_measure_is_told_after_the_others_are_over():
    crew, failed, gate, done = Crew(Halt()), threading.Event(), threading.Event(), []

    def bad() -> None:
        failed.set()
        raise RuntimeError("DUMMY")

    def slow() -> None:
        assert gate.wait(LIMIT_S)
        done.append("slow")

    def run() -> None:
        with pytest.raises(RuntimeError):
            crew.each({1: bad, 2: slow})
        done.append("told")
    turn = threading.Thread(target=run)
    turn.start()
    assert failed.wait(LIMIT_S)
    turn.join(0.2)
    assert turn.is_alive(), "ход ушёл раньше своего замера"
    gate.set()
    turn.join(LIMIT_S)
    assert done == ["slow", "told"]


def test_the_stop_does_not_wait_for_a_measure_and_does_not_cut_it():
    before = frozenset(threading.enumerate())
    halt = Halt()
    crew, begun, gate, got = Crew(halt), threading.Barrier(3), threading.Event(), []

    def slow() -> str:
        begun.wait(LIMIT_S)
        assert gate.wait(LIMIT_S)
        return "ok"
    turn = threading.Thread(target=lambda: got.append(crew.each({1: slow, 2: slow})))
    turn.start()
    begun.wait(LIMIT_S)
    halt.set()                                             # вернулась, пока замеры идут
    assert got == []
    gate.set()
    turn.join(LIMIT_S)
    assert got == [{1: "ok", 2: "ok"}]
    assert agent_main.unfinished(LIMIT_S, before=before) == []


def test_after_the_stop_no_thread_of_the_probes_holds_the_exit(request):
    before = frozenset(threading.enumerate())
    w = request.getfixturevalue("two")
    tick(w)
    assert agent_main.unfinished(0.2, before=before), "ход не занял нитей — проверять нечего"
    w.halt.set()
    assert agent_main.unfinished(LIMIT_S, before=before) == []


def test_a_turn_that_comes_after_the_stop_still_measures(two):
    before = frozenset(threading.enumerate())
    two.halt.set()
    two.route.journal.clear()
    tick(two, 4)
    assert {h.slot: h.standing for h in two.rt.slots()} == {1: "alive", 2: "alive"}
    assert {a["mark"] for op, a in two.route.journal if op == "route.probe"}, "замера не было"
    assert agent_main.unfinished(LIMIT_S, before=before) == [], "нити на один раз пережили ход"
