"""Начало остановки службы хоста в реестре заданий (`Jobs.close`): ожидание итога отвечает сразу,
новое задание — отказ, идущее задание доходит до конца, и остановка (`drain`) его дожидается.

Цена ошибки: ожидание итога, не разбуженное остановкой, — каждое обновление посреди задания
ждёт срок длинного чтения остановленного агента (до 50 с); задание, принятое после начала
остановки, обрывается выходом процесса; задание, брошенное остановкой, оставляет хост
наполовину переделанным.
"""
from __future__ import annotations

import threading
import time

import pytest

from awgbot.core.job.model import WAIT_MAX
from awgbot.core.model import Ran
from awgbot.core.os.jobs import Jobs, Outcome
from awgbot.proto.errors import ApiError

WAIT_S = 30


def _held(jobs: Jobs, kind):
    """Задание вида `kind`, которое держится событием; ответ — номер и событие конца."""
    go = threading.Event()

    def run():
        go.wait(WAIT_S)
        return Outcome(Ran("ok", how="done"))
    return jobs.start(kind, run), go


def test_close_answers_a_waiting_reader_at_once_and_drain_still_awaits_the_job():
    jobs = Jobs()
    job, go = _held(jobs, "routeprov")
    try:
        box: dict = {}
        reader = threading.Thread(target=lambda: box.update(got=jobs.wait(job, WAIT_MAX), at=time.monotonic()),
                                  daemon=True)
        reader.start()
        closed = time.monotonic()
        jobs.close()
        reader.join(5)
        assert not reader.is_alive(), "ожидание итога не разбужено остановкой"
        assert box["at"] - closed < 5
        assert box["got"].ran is None, "итога ещё нет — ответ как по сроку"
        assert [j.kind for j in jobs.running()] == ["routeprov"], "задание оборвано остановкой"
        drained = threading.Event()
        threading.Thread(target=lambda: (jobs.drain(), drained.set()), daemon=True).start()
        assert not drained.wait(0.2), "остановка не дождалась идущего задания"
        go.set()
        assert drained.wait(WAIT_S), "остановка не дождалась конца задания"
        ran = jobs.wait(job, 0).ran
        assert ran is not None and ran.end == "ok", ran
    finally:
        go.set()


def test_after_close_a_new_job_is_refused_before_drain():
    jobs = Jobs()
    jobs.close()
    with pytest.raises(ApiError) as e:
        _held(jobs, "sshdport")
    assert (e.value.name, e.value.data.get("why")) == ("busy", "update"), e.value
    assert jobs.running() == ()
