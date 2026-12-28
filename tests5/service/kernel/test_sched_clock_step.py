"""Перевод часов хоста не останавливает такты и не отодвигает сроки.

Цена ошибки: часы перевели назад на час — час не идут переключение шлюзов, сверка туннеля и пределы трафика; хост без
батарейных часов загрузился с отставшими на недели — такт, ждущий момента, опаздывает на те же недели.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import pytest
from apscheduler.schedulers import base as aps_base
from apscheduler.triggers import interval as aps_interval

from awgbot.agent import engine as engine_mod
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.scheddue import CLOCK_STEP_S, TURN_S, ClockWatch, Dues
from awgbot.agent.kernel.sched import Daily, Every, Job, OnDemand, Period
from awgbot.agent.kernel.schedrun import MONITOR_ID
from awgbot.agent.roles import SERVER_ORDER
from awgbot.agent.settings.model import KERNEL_SETTINGS
from tests5.kit import DictConf

from . import _make

NAME, SLOW, DAILY, WATCH = "traffic.poll", "traffic.sweep", "traffic.reset", "traffic.watch"
HOUR = 3600.0


class Hours:
    """Часы хоста и монотонные порознь: `step` — перевод, `run` — время идёт у обоих."""

    def __init__(self) -> None:
        self.at, self.mono = datetime(2026, 1, 15, 12, tzinfo=timezone.utc), 1000.0
        self.clock = Clock(now=lambda: self.at)

    def step(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)

    def run(self, seconds: float) -> None:
        self.step(seconds)
        self.mono += seconds

    def wall(self) -> float:
        return self.at.timestamp()

    def monotonic(self) -> float:
        return self.mono


class _Stop:
    def add_job(self, func: Any, trigger: str, **kw: Any) -> Any:
        return object()


def _sched(engine: Any, h: Hours, *jobs: Job):
    s = _make.sched(engine, DictConf(KERNEL_SETTINGS), order=SERVER_ORDER, monotonic=h.monotonic, clock=h.clock)
    s.add_all(jobs)
    s._clock_step()                                      # первая сверка: от неё считается перевод
    return s


@pytest.fixture
def real(monkeypatch):
    """Настоящий исполнитель на часах теста, на паузе: сам он ничего не запускает."""
    h = Hours()

    class At(datetime):
        @classmethod
        def now(cls, tz=None):
            return h.at.astimezone(tz)

    for module in (aps_base, aps_interval, engine_mod):
        monkeypatch.setattr(module, "datetime", At)
    e = engine_mod.Engine(lambda: timezone.utc)
    s = _sched(e, h, Job(NAME, Every(60), lambda: None, jitter=5), Job(SLOW, Every(7200), lambda: None),
               Job(DAILY, Daily(5, 15), lambda: None), Job(WATCH, Period("monitor"), lambda: None))
    e.start()
    e._real.pause()
    yield h, s, lambda name: e._real.get_job(name).next_run_time
    e.shutdown()


def test_the_periodic_jobs_keep_their_pace_when_the_clock_goes_back(real):
    h, s, at = real
    left = {n: at(n) - h.at for n in (NAME, SLOW, MONITOR_ID)}
    h.step(-HOUR)
    s._clock_step()
    assert {n: at(n) - h.at for n in left} == left, "запуск ждёт, пока часы не догонят прежний час"


def test_a_daily_job_stays_at_its_hour_when_the_clock_goes_back(real):
    h, s, at = real
    was = at(DAILY)
    h.step(-HOUR)
    s._clock_step()
    assert at(DAILY) == was


def test_a_job_already_put_by_the_new_clock_runs_once_early_and_not_late(real):
    h, s, at = real
    h.step(-HOUR)
    s._engine._real.modify_job(NAME, next_run_time=h.at + timedelta(seconds=7))
    s._clock_step()
    assert at(NAME) == h.at


def test_a_step_shorter_than_the_period_is_not_waited_out(real):
    """Остаток вместе с переводом укладывается в период — по одному сроку перевода не видно."""
    h, s, at = real
    h.run(5400)
    left = at(SLOW) - h.at
    h.step(-1200)
    s._clock_step()
    assert at(SLOW) - h.at == left


def test_the_thread_looks_at_the_clock_often_enough():
    assert TURN_S <= 10, "перевод короче оборота исполнитель переждал бы сам — стоя"


def test_no_step_moves_nothing(real):
    h, s, at = real
    was = {n: at(n) for n in (NAME, SLOW, DAILY, MONITOR_ID)}
    h.run(30)
    h.step(CLOCK_STEP_S / 2)
    s._clock_step()
    assert {n: at(n) for n in was} == was


@pytest.mark.parametrize("step, left", [(14 * 24 * HOUR, 0.0), (-HOUR, HOUR), (HOUR / 2, HOUR / 2)])
def test_a_run_at_a_moment_follows_the_new_clock(step: float, left: float):
    h = Hours()
    run: Callable[[], Any] = lambda: h.clock.after(int(HOUR))
    s = _sched(_Stop(), h, Job(NAME, OnDemand(), run))
    s.run_now(NAME)
    assert s.due()[NAME] == pytest.approx(HOUR)
    h.step(step)
    s._clock_step()
    assert s.due()[NAME] == pytest.approx(left)


def test_a_moment_set_after_the_step_is_not_moved_twice():
    h = Hours()
    s = _sched(_Stop(), h, Job(NAME, OnDemand(), lambda: h.clock.after(600)))
    h.step(-HOUR)
    s.run_now(NAME)                                      # ход прошёл раньше, чем поток заметил перевод
    s._clock_step()
    assert s.due()[NAME] == pytest.approx(600)


def test_a_delay_in_seconds_does_not_depend_on_the_clock():
    h = Hours()
    s = _sched(_Stop(), h, Job(NAME, OnDemand(), lambda: None), Job(SLOW, OnDemand(), lambda: None))
    s.timer().after(NAME, 300)
    h.step(HOUR)
    s._clock_step()
    assert s.due() == {NAME: pytest.approx(300)}


def test_a_failure_of_the_engine_does_not_end_the_thread():
    class Broken(_Stop):
        def clock_moved(self, step: float) -> None:
            raise RuntimeError("DUMMY")

    h = Hours()
    s = _sched(Broken(), h, Job(NAME, OnDemand(), lambda: None))
    h.step(-HOUR)
    s._clock_step()


def test_one_run_answers_every_reason_and_leaves_the_delayed_one():
    h = Hours()
    d = Dues(h.monotonic, h.wall)
    d.moment(NAME, 50)
    d.reason(NAME, 10)
    d.later(NAME, 90)
    h.run(10)
    assert d.ready() == [NAME]
    assert d.left() == {NAME: pytest.approx(80)}, "момент исполнен тем же ходом, отложенный запуск ждёт своего срока"


def test_the_watch_counts_a_step_once_and_ignores_a_slow_drift():
    h = Hours()
    w = ClockWatch(h.monotonic, h.wall)
    assert w.step() == 0.0
    for _ in range(10):
        h.run(60)
        h.step(0.5)
        assert w.step() == 0.0
    h.step(-HOUR)
    assert w.step() == pytest.approx(-HOUR)
    assert w.step() == 0.0
