"""Такт перехода идёт раз в `TICK_S`, только пока переход есть, что бы ни случилось с ходом; без перехода — один
страховочный ход раз в `GUARD_S`.

Цена ошибки: ход, который некому поставить, — шлюз остаётся на неработающих ключах и не вернётся сам; ход, отложенный
после сбоя на минуту и дольше, — возврат на прежние ключи позже срока сервера; ход каждые десять секунд без перехода —
две трети всей работы планировщика шлюза впустую.

Планировщик настоящий (правило сбоя — его), часы стоят: `Rig.run_for` двигает их по секунде и исполняет запуски, чей
срок наступил, — как поток планировщика и исполнитель расписания.
"""
from __future__ import annotations

import sqlite3
from dataclasses import replace
from typing import Any, Callable

import pytest

from awgbot.agent.gw.rekey import build as rekey_build
from awgbot.agent.gw.rekey import link, search
from awgbot.agent.gw.rekey.model import GUARD_S, SWITCH_S, TICK_S
from awgbot.agent.gw.rekey.store import Store
from awgbot.agent.kernel import starts
from awgbot.agent.kernel.errors import WriteBusy
from awgbot.agent.kernel.schedrun import Scheduler
from awgbot.agent.kernel.wiring import Solo

from ._make import (K_NEW, K_OLD, NEW2, RID, RID2, SERVER, STEP, Proc, _deps, invited, keys_of, next_word, server_word,
                    switched)

HOUR = 3600


class Engine:
    """Исполнитель расписания: периодические задания идут по сетке от старта, опоздавшие схлопываются."""

    def __init__(self, now: Callable[[], float]) -> None:
        self._now = now
        self.jobs: list[list[Any]] = []                 # [ход, период, следующий срок]

    def add_job(self, func: Callable[[], None], trigger: str, **kw: Any) -> None:
        if trigger == "interval":
            self.jobs.append([func, kw["seconds"], self._now() + kw["seconds"]])

    def run_due(self) -> None:
        for job in self.jobs:
            if self._now() >= job[2]:
                job[0]()
                while job[2] <= self._now():
                    job[2] += job[1]


class Rig:
    """Процесс агента: модуль собран над базой стенда и настоящим планировщиком; `runs` — моменты ходов такта, с."""

    def __init__(self, w: Any, *, start: bool = True) -> None:
        self.w = w
        self.clock = w.st.clock
        self.engine = Engine(self.clock.monotonic)
        self.sched = Scheduler(self.engine, w.st.conf, role="gateway", monotonic=self.clock.monotonic,
                               clock=self.clock.clock)
        self.sched.writes_by(Solo())
        built = rekey_build.build(replace(w.st.base, timer=self.sched.timer()), **_deps(w.scene))
        self.p = Proc(built)
        self.runs: list[float] = []
        self.zero = self.clock.monotonic()
        self.sched.add_all([replace(j, run=self._seen(j.run)) for j in built.jobs])
        if start:
            starts.run((built,), after_listen=False)

    def _seen(self, run: Callable[[], Any]) -> Callable[[], Any]:
        def seen() -> Any:
            self.runs.append(self.clock.monotonic() - self.zero)
            return run()
        return seen

    def run_for(self, seconds: int) -> list[float]:
        """Прошло `seconds`; ответ — моменты ходов за это время (от сборки)."""
        before = len(self.runs)
        end = self.clock.monotonic() + seconds
        while self.clock.monotonic() < end:
            self.clock.shift(seconds=1)
            for name in self.sched._dues.ready():
                self.sched.run_now(name)
            self.engine.run_due()
        return self.runs[before:]


def every(start: int, end: int) -> list[float]:
    return [float(t) for t in range(start, end + 1, TICK_S)]


def guards(end: int) -> list[float]:
    return [float(t) for t in range(GUARD_S, end + 1, GUARD_S)]


def test_without_a_change_only_the_guard_runs(w):
    r = Rig(w)
    assert r.run_for(HOUR) == guards(HOUR), "такт идёт, хотя перехода нет"


def test_a_word_that_leaves_no_record_starts_nothing(w):
    r = Rig(w)
    r.p.word("link_go", server_word("link_go", {"id": RID}))
    r.p.word("link_cancel", server_word("link_cancel", {"id": RID}))
    r.p.word("link_next", next_word(text=NEW2.replace("10.99.0.2/30", "10.99.1.2/30")))
    r.p.part.opened(SERVER)
    assert r.p.api.state() is None and r.run_for(HOUR) == guards(HOUR)


# ── каждый путь, после которого запись есть ──────────────────────────────────
def _invited(r: Rig) -> None:
    invited(r.p)


def _declined(r: Rig) -> None:
    r.w.scene.outcomes = ["failed"]
    switched(r.w.st, r.p)


def _switched(r: Rig) -> None:
    switched(r.w.st, r.p)


def _pending(r: Rig) -> None:
    r.w.scene.outcomes = ["busy"] * 100
    switched(r.w.st, r.p)


def _followed(r: Rig) -> None:
    switched(r.w.st, r.p)
    r.w.scene.session = K_OLD                           # сервер ответил на прежних ключах, а стоят новые
    r.p.part.opened(SERVER)


@pytest.mark.parametrize("begin, phase", [(_invited, "ready"), (_declined, "declined"), (_switched, "switched"),
                                          (_pending, "switched"), (_followed, "back")])
def test_once_there_is_a_record_the_tick_runs_every_ten_seconds(w, begin, phase):
    r = Rig(w)
    begin(r)
    state = r.p.api.state()
    assert state is not None and state.phase == phase
    assert r.run_for(80) == every(10, 80)


def test_keys_after_a_pairing_code_that_displace_a_change_are_led_too(w):
    r = Rig(w)
    switched(w.st, r.p)
    r.p.word("link_next", next_word(RID2, NEW2, auto="join"))
    assert r.p.api.state().phase == "ready" and r.run_for(60) == every(10, 60)


def test_a_word_that_failed_after_writing_the_record_is_led_by_the_tick(w, monkeypatch):
    r = Rig(w)
    with monkeypatch.context() as m:
        m.setattr(link, "reply", _raise(RuntimeError("DUMMY")))
        with pytest.raises(RuntimeError):
            invited(r.p)
    assert r.p.api.state().phase == "ready" and r.run_for(30) == every(10, 30)


# ── конец перехода и новый переход ───────────────────────────────────────────
def test_the_tick_stops_when_the_change_is_over_and_starts_again_with_the_next_one(w):
    r = Rig(w)
    invited(r.p)
    assert r.run_for(15) == [10.0]
    r.p.word("link_cancel", server_word("link_cancel", {"id": RID}))
    assert r.run_for(HOUR) == [20.0, *guards(HOUR)], "запись снята: допустим один пустой ход, уже ждавший срока"
    at = r.clock.monotonic() - r.zero
    invited(r.p, RID2, NEW2)
    assert r.run_for(30) == [at + 10, at + 20, at + 30]


def test_a_new_change_right_after_a_cancelled_one_is_not_left_without_the_tick(w):
    r = Rig(w)
    invited(r.p)
    r.run_for(12)
    r.p.word("link_cancel", server_word("link_cancel", {"id": RID}))
    r.run_for(3)
    invited(r.p, RID2, NEW2)                            # прежний ход ещё ждёт своего срока
    assert r.run_for(25) == [20.0, 30.0, 40.0]


def test_a_new_change_soon_after_the_last_empty_run_gets_its_own_tick(w):
    r = Rig(w)
    invited(r.p)
    r.run_for(12)
    r.p.word("link_cancel", server_word("link_cancel", {"id": RID}))
    assert r.run_for(12) == [20.0]                      # пустой ход прошёл и следующего не поставил
    invited(r.p, RID2, NEW2)
    assert r.run_for(30) == [34.0, 44.0, 54.0]


def test_a_lost_run_is_put_again_by_the_next_word(w):
    r = Rig(w)
    switched(w.st, r.p)
    r.sched.timer().cancel(STEP)                        # ход пропал, модуль об этом не знает
    assert r.run_for(3 * TICK_S) == []
    r.p.word("link_next", next_word())
    assert r.run_for(30) == [40.0, 50.0, 60.0]


def test_a_lost_run_without_any_word_is_put_again_by_the_guard(w):
    r = Rig(w)
    switched(w.st, r.p)
    r.sched.timer().cancel(STEP)
    assert r.run_for(GUARD_S + 30) == every(GUARD_S, GUARD_S + 30)
    assert keys_of(w.scene.live).priv == K_OLD, "шлюз остался на неработающих ключах"


# ── перезапуск ───────────────────────────────────────────────────────────────
def test_after_a_restart_in_the_middle_of_a_change_the_tick_goes_on(w):
    switched(w.st, Rig(w).p)
    r = Rig(w)
    assert r.run_for(60) == every(10, 60)
    r.run_for(SWITCH_S)
    assert keys_of(w.scene.live).priv == K_OLD, "после перезапуска прежние ключи не вернулись"


def test_a_failed_start_step_still_leaves_the_tick_running(w, monkeypatch):
    switched(w.st, Rig(w).p)
    with monkeypatch.context() as m:
        m.setattr(search, "_step", _raise(RuntimeError("DUMMY")))
        r = Rig(w)
    assert r.run_for(60) == every(10, 60)


# ── сбой хода ────────────────────────────────────────────────────────────────
def _raise(e: Exception) -> Callable[..., Any]:
    def body(*args: Any, **kw: Any) -> Any:
        raise e
    return body


@pytest.mark.parametrize("where, name, error", [
    (search, "_step", RuntimeError("DUMMY")), (search, "_step", WriteBusy()),
    (Store, "rec", sqlite3.OperationalError("DUMMY"))], ids=["body", "write_busy", "read"])
def test_a_failed_run_is_repeated_in_ten_seconds_and_not_by_the_retry_ladder(w, monkeypatch, where, name, error):
    """Сбои подряд темпа не меняют: ни лестницы повторов планировщика, ни ожидания страховочного хода."""
    r = Rig(w)
    switched(w.st, r.p)
    with monkeypatch.context() as m:
        m.setattr(where, name, _raise(error))
        assert r.run_for(GUARD_S - 5) == every(10, GUARD_S - 10)
        assert r.sched.failures() == {STEP: 29}, "сбой хода не дошёл до планировщика"
    assert sorted(set(r.run_for(65))) == every(GUARD_S, GUARD_S + 60)


def test_the_old_keys_come_back_in_their_term_though_the_runs_before_it_failed(w, monkeypatch):
    r = Rig(w)
    switched(w.st, r.p)
    with monkeypatch.context() as m:
        m.setattr(search, "_step", _raise(RuntimeError("DUMMY")))
        r.run_for(SWITCH_S - 5)
    assert keys_of(w.scene.live).priv == K_NEW
    r.run_for(5 + TICK_S)
    assert keys_of(w.scene.live).priv == K_OLD, "сбои ходов отодвинули возврат на прежние ключи"


# ── срок хода не сдвигают ни слова, ни долгий ход ────────────────────────────
def test_words_repeated_more_often_than_the_tick_do_not_push_it_back(w):
    r = Rig(w)
    switched(w.st, r.p)
    for _ in range(25):
        r.p.word("link_next", next_word())
        r.run_for(4)
    assert r.runs == every(10, 100)
    assert keys_of(w.scene.live).priv == K_OLD, "повторы слов отодвинули возврат на прежние ключи"


def test_a_long_run_keeps_the_next_one_on_the_grid(w):
    r = Rig(w)
    w.scene.outcomes = ["busy", "busy", "ok"]
    switched(w.st, r.p)
    slow = iter((12,))
    w.scene.on_switch = lambda text: w.st.clock.shift(seconds=next(slow, 0))
    assert r.run_for(40) == [10.0, 30.0, 40.0], "следующий ход отсчитан от конца долгого, а не по сетке такта"
