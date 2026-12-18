"""Поток ожидания `gw-notes`: новая строка очереди уходит серверу без чужой побудки; повтор после «полно» — по сроку;
остановка процесса кончает поток сразу; сбой хода не кончает отдачу.

Цена ошибки: уведомление при открытой сессии ждёт следующего ответа сервера или новой сессии (часами); после
«полно» шлюз молчит до новой сессии; остановка агента ждёт поток до срока опроса; один сбой базы — и уведомления
больше не уходят до перезапуска агента.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.gw.notes import model, pump as pump_mod
from tests5.service.notify.test_eventq_delivery import Watched

from ._kit import WAIT_S, Stand


@pytest.fixture
def s(tmp_path):
    stand = Stand(tmp_path)
    yield stand
    stand.close()


def test_no_waiter_before_the_first_plain_session(s):
    s.emit()
    assert s.part._thread is None and s.channel.sent == []


def test_a_new_row_goes_to_the_server_by_the_waiter_alone(s):
    cond = Watched()
    s.q.queue._ring._cond = cond
    s.open()
    assert cond.waiting.wait(timeout=WAIT_S), "поток не ждёт новых строк"
    a = s.emit()
    assert s.channel.went.wait(timeout=WAIT_S), "новая строка не ушла"
    assert s.channel.ns() == [a]


def test_the_stop_of_the_process_ends_the_waiter_at_once(s):
    cond = Watched()
    s.q.queue._ring._cond = cond
    s.open()
    assert cond.waiting.wait(timeout=WAIT_S), "поток не ждёт новых строк"
    s.halt.set()
    s.part._thread.join(timeout=WAIT_S)
    assert not s.part._thread.is_alive(), "поток ждёт срока опроса после остановки"


def test_the_waiter_waits_no_longer_than_the_term_of_a_retry_after_full(s):
    a = s.emit()
    s.pump.opened()
    s.answer(a, ok=False, why="full")
    s.mono.t += model.HOLD_S * (1 - model.HOLD_JITTER) - 5      # до повтора — 5 с, короче срока опроса
    waits: list[int] = []
    real = s.eventq.forward

    def forward(after=0, timeout_s=0):
        if timeout_s:
            waits.append(timeout_s)
            s.halt.set()
            return []
        return real(after=after, timeout_s=timeout_s)

    s.eventq.forward = forward
    s.pump.loop(s.halt)
    assert waits == [6], "поток ждёт новых строк дольше срока повтора после «полно»"


def _turns(s, *, after_wait=None):
    """Ход потока с подставным `forward`: ожидание (`timeout_s` > 0) кончается по сроку пусто, второе ожидание —
    остановка; чтения без ожидания (отправка) считаются."""
    reads: list[int] = []
    waits: list[int] = []
    real = s.eventq.forward

    def forward(after=0, timeout_s=0):
        if timeout_s:
            waits.append(timeout_s)
            if len(waits) == 1 and after_wait is not None:
                after_wait()
            if len(waits) > 1:
                s.halt.set()
            return []
        reads.append(after)
        return real(after=after, timeout_s=timeout_s)

    s.eventq.forward = forward
    s.pump.loop(s.halt)
    return reads


def test_a_quiet_turn_reads_the_queue_only_by_its_wait(s):
    s.emit()
    s.pump.opened()
    assert s.channel.ns() != []
    assert _turns(s) == [], "ход без новых строк и без срока повтора отправлял"


def test_a_turn_whose_retry_term_is_over_sends_again(s):
    a = s.emit()
    s.pump.opened()
    s.answer(a, ok=False, why="full")

    def over():
        s.mono.t += model.HOLD_S * (1 + model.HOLD_JITTER) + 1

    assert _turns(s, after_wait=over), "срок повтора после «полно» вышел, а ход не отправил"
    assert s.channel.ns() == [a, a]


def test_a_failed_turn_pauses_and_the_waiter_goes_on(s, monkeypatch):
    turns: list[float] = []
    real_wait = threading.Event.wait

    def forward(after=0, timeout_s=0):
        turns.append(timeout_s)
        if len(turns) == 1:
            raise RuntimeError("база занята")
        s.halt.set()
        return []

    def wait(self, timeout=None):
        turns.append(-timeout)                                  # пауза после сбоя — без настоящего ожидания
        return real_wait(self, 0)

    s.eventq.forward = forward
    monkeypatch.setattr(threading.Event, "wait", wait)
    s.pump.loop(s.halt)
    assert turns == [model.WAIT_S, -model.FAIL_PAUSE_S, model.WAIT_S], "после сбоя хода отдача кончилась"
    assert pump_mod.FAIL_PAUSE_S == model.FAIL_PAUSE_S
