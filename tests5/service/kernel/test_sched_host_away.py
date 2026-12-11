"""Долгая задача, которой не ответила служба хоста: строка одна на пропажу, без трассы, перезапуск с прежней
паузой; первый ответ после пропажи у `peers.watch` — строка «на связи».

Цена ошибки: перезапуск службы хоста оставляет в журнале агента ERROR с трассой на каждую попытку — пропажа
соседа выглядит сбоем агента, и настоящий сбой в этом шуме теряется.
"""
from __future__ import annotations

import logging
import threading

import pytest

from awgbot.agent.kernel.host.errors import HostRefusal, HostRefused
from awgbot.agent.settings.model import KERNEL_SETTINGS
from awgbot.agent.roles import SERVER_ORDER
from tests5.kit import DictConf

from . import _make
from .test_sched import Engine, Mono


def _away() -> HostRefused:
    return HostRefused(HostRefusal(op="iface.conf_wait", code="unavailable", why="io"))


def test_a_task_the_host_service_does_not_answer_says_so_once_without_a_trace(monkeypatch, caplog):
    from awgbot.agent.kernel import schedrun
    from awgbot.agent.kernel.sched import Task

    monkeypatch.setattr(schedrun.random, "uniform", lambda a, b: 1.0)
    s = _make.sched(Engine(), DictConf(KERNEL_SETTINGS), order=SERVER_ORDER, monotonic=Mono())
    pauses: list[float] = []

    class Stop(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            pauses.append(float(timeout or 0))
            return self.is_set()

    s._stop = s._tasks._stop = Stop()
    runs = iter([_away(), _away(), _away(), RuntimeError("DUMMY"), None])

    def run(stop: threading.Event) -> None:
        got = next(runs)
        if got is None:
            stop.set()
            return
        raise got

    task = Task("peers.watch", run)
    s.tasks([task])
    with caplog.at_level(logging.INFO, logger="awgbot.kernel.sched"):
        s._tasks._run(task)
    records = [r for r in caplog.records if r.name == "awgbot.kernel.sched"]
    away = [r for r in records if r.levelno == logging.WARNING]
    assert len(away) == 1 and away[0].exc_info is None, "пропажа службы хоста сказана не одной строкой без трассы"
    failed = [r for r in records if r.levelno == logging.ERROR]
    assert len(failed) == 1 and failed[0].exc_info is not None, "настоящий сбой задачи потерял трассу"
    assert pauses == [1, 2, 4, 8], "пауза перезапуска при пропаже службы хоста не прежняя"


def test_the_watch_says_the_host_service_is_back_once_after_it_answers_again(caplog):
    from types import SimpleNamespace

    from awgbot.agent.peers.watch import Watcher

    class Stop(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            return self.is_set()                          # пауза пережидания пропажи — без часов

    stop = Stop()
    answers = iter([_away(), "r1", "r2"])

    class Host:
        def conf_wait(self, iface: str, seen: str | None, seconds: int) -> object:
            got = next(answers, None)
            if isinstance(got, Exception):
                raise got
            if got is None or got == "r2":
                stop.set()
            return SimpleNamespace(rev=got or "r2", foreign=False, known=False, left=None)

    lanes = SimpleNamespace(served=lambda: [SimpleNamespace(name="awg0")], forget=lambda name: None)
    sweeper = SimpleNamespace(pending=lambda: False, sweep=lambda noted=None: None)
    w = Watcher(lanes=lanes, host=Host(), sweeper=sweeper, store=None, events=None)  # type: ignore[arg-type]
    with caplog.at_level(logging.INFO, logger="awgbot.peers"):
        w.run(stop)                                       # пропажу поток интерфейса пережидает сам
    back = [r for r in caplog.records if r.name == "awgbot.peers" and r.levelno == logging.INFO]
    assert len(back) == 1, "возврат службы хоста не сказан или сказан не один раз"


def _refusal(why: str) -> HostRefused:
    return HostRefused(HostRefusal(op="iface.conf_wait", code="unavailable", why=why))


def _drive(monkeypatch, caplog, outcomes: list) -> list[logging.LogRecord]:
    """Долгая задача по череде исходов: исключение — отказ хода, `None` — остановка, число — ход прожил столько
    секунд и отказал пропажей службы хоста. Ответ — строки журнала планировщика."""
    from awgbot.agent.kernel import schedrun
    from awgbot.agent.kernel.sched import Task

    monkeypatch.setattr(schedrun.random, "uniform", lambda a, b: 1.0)
    mono = Mono()
    s = _make.sched(Engine(), DictConf(KERNEL_SETTINGS), order=SERVER_ORDER, monotonic=mono)

    class Stop(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            return self.is_set()

    s._stop = s._tasks._stop = Stop()
    runs = iter(outcomes)

    def run(stop: threading.Event) -> None:
        got = next(runs)
        if got is None:
            stop.set()
            return
        if isinstance(got, (int, float)):
            mono.now += got
            raise _away()
        raise got

    task = Task("peers.watch", run)
    s.tasks([task])
    with caplog.at_level(logging.INFO, logger="awgbot.kernel.sched"):
        s._tasks._run(task)
    return [r for r in caplog.records if r.name == "awgbot.kernel.sched"]


@pytest.mark.parametrize("why", ["internal", "version", "frame", "parse", "limit", "scripts"])
def test_a_refusal_of_a_live_host_service_is_an_error_with_its_trace_not_an_absence(monkeypatch, caplog, why):
    records = _drive(monkeypatch, caplog, [_refusal(why), None])
    assert not [r for r in records if r.levelno == logging.WARNING], "отказ живой службы хоста сказан пропажей"
    failed = [r for r in records if r.levelno == logging.ERROR]
    assert len(failed) == 1 and failed[0].exc_info is not None, "отказ живой службы хоста потерял трассу"


@pytest.mark.parametrize("why", ["absent", "connect", "unsent", "io", "closed"])
def test_each_transport_refusal_is_an_absence_of_one_line(monkeypatch, caplog, why):
    records = _drive(monkeypatch, caplog, [_refusal(why), _refusal(why), None])
    away = [r for r in records if r.levelno == logging.WARNING]
    assert len(away) == 1 and away[0].exc_info is None and not [r for r in records if r.levelno == logging.ERROR]


def test_a_task_that_lived_past_its_pause_tells_a_new_absence_again(monkeypatch, caplog):
    # пропажа, ход дольше паузы (служба хоста вернулась и снова пропала), короткий ход — та же пропажа
    records = _drive(monkeypatch, caplog, [_away(), 30, _away(), None])
    away = [r for r in records if r.levelno == logging.WARNING]
    assert len(away) == 2, "новая пропажа после возврата службы хоста не сказана"


def test_a_task_refused_the_write_lock_says_so_without_a_trace_and_restarts_by_its_ladder(monkeypatch, caplog):
    from awgbot.agent.kernel import schedrun
    from awgbot.agent.kernel.errors import WriteBusy
    from awgbot.agent.kernel.sched import Task

    monkeypatch.setattr(schedrun.random, "uniform", lambda a, b: 1.0)
    s = _make.sched(Engine(), DictConf(KERNEL_SETTINGS), order=SERVER_ORDER, monotonic=Mono())
    pauses: list[float] = []

    class Stop(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            pauses.append(float(timeout or 0))
            return self.is_set()

    s._stop = s._tasks._stop = Stop()
    runs = iter([WriteBusy(), WriteBusy(), None])

    def run(stop: threading.Event) -> None:
        got = next(runs)
        if got is None:
            stop.set()
            return
        raise got

    task = Task("peers.watch", run)
    s.tasks([task])
    with caplog.at_level(logging.INFO, logger="awgbot.kernel.sched"):
        s._tasks._run(task)
    records = [r for r in caplog.records if r.name == "awgbot.kernel.sched"]
    assert [(r.levelno, r.exc_info) for r in records] == [(logging.WARNING, None)] * 2, \
        "занятая база в задаче — не строка без трассы на каждый отказ"
    assert pauses == [1, 2], "перезапуск задачи после занятой базы — не по своей лестнице"
