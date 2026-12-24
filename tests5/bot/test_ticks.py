"""Суточные такты бота (`bot/ticks.py`) на подставных часах: момент — стенные часы пояса показа плюс сдвиг
вперёд, догон на старте, ожидание отрезками с пересчётом при шаге часов и смене пояса, один запуск за раз,
упавший запуск не останавливает такт, остановка снимает ожидание сразу.

Цена ошибки: такт в одну и ту же секунду каждые сутки — маячок; такт через 24 часа от прошлого в сутки перехода
времени уходит на час; шаг часов на узле без часов реального времени (chrony после старта) сдвигает такт на
величину шага; накопившиеся запуски после долгого простоя бьют в Telegram пачкой; упавший такт молча кончается
навсегда — «Скрыть» перестаёт сниматься.
"""
from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime, time, timedelta, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from awgbot.bot import ticks

UTC3 = timezone(timedelta(hours=3))
UTC5 = timezone(timedelta(hours=5))
START = datetime(2026, 10, 27, 14, 5, tzinfo=UTC3)


class Sim:
    """Подставные часы и пояс: сон сдвигает часы на свою длину; `on_nap(n)` — что случится после n-го сна."""

    def __init__(self, start: datetime, tz: tzinfo) -> None:
        self.t = start.astimezone(timezone.utc)                  # часы хоста — абсолютное время
        self.tz = tz
        self.naps: list[float] = []
        self.runs: list[tuple[datetime, tzinfo]] = []
        self.on_nap: Any = None

    def now(self) -> datetime:
        return self.t

    async def zone(self) -> tzinfo:
        return self.tz

    async def sleep(self, s: float) -> None:
        assert 0 < s <= ticks.NAP_S
        self.naps.append(s)
        self.t += timedelta(seconds=s)
        if self.on_nap is not None:
            self.on_nap(len(self.naps))
        await asyncio.sleep(0)

    async def job(self, now: datetime, tz: tzinfo) -> None:
        self.runs.append((now, tz))


async def runs(sim: Sim, daily: ticks.Daily, n: int, rnd: Any) -> list[tuple[datetime, tzinfo]]:
    task = asyncio.ensure_future(ticks.run(daily, zone=sim.zone, now=sim.now, sleep=sim.sleep, rnd=rnd))
    try:
        for _ in range(200_000):
            if len(sim.runs) >= n or task.done():
                break
            await asyncio.sleep(0)
        assert len(sim.runs) >= n, sim.runs
        return sim.runs[:n]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def snap(sim: Sim, startup: tuple[float, float] = (30, 120), job: Any = None) -> ticks.Daily:
    return ticks.Daily("listsnap", (0, 1), 300, startup, job or sim.job)


def near(a: datetime, b: datetime) -> bool:
    return abs((a - b).total_seconds()) < 1


async def test_the_moment_is_the_wall_time_of_the_show_zone_plus_a_forward_shift():
    sim = Sim(START, UTC3)
    asked: list[tuple[float, float]] = []

    def rnd(a: float, b: float) -> float:
        asked.append((a, b))
        return b
    got = await runs(sim, snap(sim), 3, rnd)
    assert near(got[0][0], START + timedelta(seconds=120))                        # догон
    assert near(got[1][0], datetime(2026, 10, 28, 0, 6, tzinfo=UTC3))
    assert near(got[2][0], datetime(2026, 10, 29, 0, 6, tzinfo=UTC3))
    assert asked[:3] == [(30, 120), (0, 300), (0, 300)]
    assert max(sim.naps) <= ticks.NAP_S


async def test_on_the_day_the_clocks_go_back_the_tick_stays_at_wall_0001():
    berlin = ZoneInfo("Europe/Berlin")
    sim = Sim(datetime(2026, 10, 24, 12, 0, tzinfo=berlin), berlin)
    got = await runs(sim, snap(sim, (0, 0)), 3, lambda a, b: 0.0)
    walls = [g[0].astimezone(berlin) for g in got[1:]]
    assert [(w.date().day, w.time()) for w in walls] == [(25, time(0, 1)), (26, time(0, 1))]
    assert got[2][0] - got[1][0] == timedelta(hours=25)                           # сутки перехода длиннее


async def test_the_catch_up_comes_30_to_120_seconds_after_the_start_and_differs():
    delays = []
    for seed in (1, 2):
        sim = Sim(START, UTC3)
        got = await runs(sim, snap(sim), 1, random.Random(seed).uniform)
        delays.append((got[0][0] - START).total_seconds())
    assert all(30 <= d <= 120 for d in delays) and delays[0] != delays[1]


async def test_a_clock_step_back_while_waiting_keeps_the_wall_moment():
    sim = Sim(START, UTC3)
    sim.on_nap = lambda n: setattr(sim, "t", sim.t - timedelta(hours=1)) if n == 5 else None
    got = await runs(sim, snap(sim, (0, 0)), 2, lambda a, b: b)
    assert near(got[1][0], datetime(2026, 10, 28, 0, 6, tzinfo=UTC3))


async def test_a_clock_step_forward_over_days_gives_one_late_run_not_one_per_day():
    sim = Sim(START, UTC3)
    jumped = START + timedelta(days=3, seconds=5 * 300)
    sim.on_nap = lambda n: setattr(sim, "t", sim.t + timedelta(days=3)) if n == 5 else None
    got = await runs(sim, snap(sim, (0, 0)), 3, lambda a, b: 0.0)
    assert near(got[1][0], jumped)                                                # опоздавший — не выброшен
    assert near(got[2][0], datetime(2026, 10, 31, 0, 1, tzinfo=UTC3))             # дальше — по расписанию


async def test_a_zone_change_while_waiting_moves_the_moment_to_the_new_zone():
    sim = Sim(START, UTC3)
    sim.on_nap = lambda n: setattr(sim, "tz", UTC5) if n == 3 else None
    got = await runs(sim, snap(sim, (0, 0)), 2, lambda a, b: 0.0)
    assert near(got[1][0], datetime(2026, 10, 28, 0, 1, tzinfo=UTC5)) and got[1][1] == UTC5


async def test_a_failed_run_is_a_journal_line_and_the_next_one_comes(caplog):
    caplog.set_level(logging.WARNING, logger="awgbot.bot.ticks")
    sim = Sim(START, UTC3)

    async def job(now: datetime, tz: tzinfo) -> None:
        sim.runs.append((now, tz))
        if len(sim.runs) == 1:
            raise RuntimeError("DUMMY")
    got = await runs(sim, snap(sim, (0, 0), job), 2, lambda a, b: 0.0)
    assert near(got[1][0], datetime(2026, 10, 28, 0, 1, tzinfo=UTC3))
    assert [r.levelname for r in caplog.records if r.name == "awgbot.bot.ticks"] == ["WARNING"]


async def test_a_second_run_does_not_start_while_the_first_one_goes():
    sim = Sim(START, UTC3)
    release = asyncio.Event()

    async def job(now: datetime, tz: tzinfo) -> None:
        sim.runs.append((now, tz))
        if len(sim.runs) == 1:
            sim.t += timedelta(days=2)                                            # запуск идёт двое суток
            await release.wait()
    task = asyncio.ensure_future(ticks.run(snap(sim, (0, 0), job), zone=sim.zone, now=sim.now, sleep=sim.sleep,
                                           rnd=lambda a, b: 0.0))
    try:
        for _ in range(200):
            await asyncio.sleep(0)
        assert len(sim.runs) == 1
        late = sim.t
        release.set()
        for _ in range(200_000):
            if len(sim.runs) >= 3:
                break
            await asyncio.sleep(0)
        assert near(sim.runs[1][0], late)                                         # один опоздавший, не два
        assert near(sim.runs[2][0], datetime(2026, 10, 30, 0, 1, tzinfo=UTC3))
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_the_stop_cancels_the_wait_at_once():
    sim = Sim(START, UTC3)
    asleep = asyncio.Event()

    async def forever(s: float) -> None:
        asleep.set()
        await asyncio.get_running_loop().create_future()
    task = asyncio.ensure_future(ticks.run(snap(sim, (0, 0)), zone=sim.zone, now=sim.now, sleep=forever,
                                           rnd=lambda a, b: 0.0))
    await asyncio.wait_for(asleep.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)


def test_next_wall_is_strictly_after_the_reference():
    at = datetime(2026, 10, 28, 0, 1, tzinfo=UTC3)
    assert ticks.next_wall(at, UTC3, (0, 1)) == at + timedelta(days=1)
    assert ticks.next_wall(at - timedelta(seconds=1), UTC3, (0, 1)) == at


# ── сбой чтения пояса, опорный момент, стартовая задержка, повтор отложенного ──

async def test_a_failed_zone_read_keeps_the_tick_alive_with_one_journal_line(caplog):
    caplog.set_level(logging.WARNING, logger="awgbot.bot.ticks")
    sim = Sim(START, UTC3)
    calls = 0

    async def zone() -> tzinfo:
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise OSError("DUMMY")
        return UTC3
    sim.zone = zone                                                               # type: ignore[method-assign]
    got = await runs(sim, snap(sim, (0, 0)), 2, lambda a, b: 0.0)
    assert got[0][1] == timezone.utc                                              # на старте — UTC
    assert near(got[1][0], datetime(2026, 10, 28, 0, 1, tzinfo=UTC3)) and got[1][1] == UTC3
    lines = [r for r in caplog.records if r.name == "awgbot.bot.ticks"]
    assert len(lines) == 1 and "DUMMY" not in caplog.text


async def test_a_clock_step_back_right_after_the_daily_run_gives_the_next_run_only_next_day():
    sim = Sim(START, UTC3)

    async def job(now: datetime, tz: tzinfo) -> None:
        sim.runs.append((now, tz))
        if len(sim.runs) == 2:
            sim.t -= timedelta(hours=1)
    got = await runs(sim, snap(sim, (0, 0), job), 3, lambda a, b: 0.0)
    assert near(got[1][0], datetime(2026, 10, 28, 0, 1, tzinfo=UTC3))
    assert near(got[2][0], datetime(2026, 10, 29, 0, 1, tzinfo=UTC3))


async def test_a_zone_change_to_a_lagging_one_after_the_run_comes_at_once_when_its_moment_passed():
    sim = Sim(START, UTC5)
    mark: list[int] = []

    async def job(now: datetime, tz: tzinfo) -> None:
        sim.runs.append((now, tz))
        if len(sim.runs) == 2:
            mark.append(len(sim.naps))
    # через три часа после суточного запуска в 00:01 (UTC+5) пояс становится UTC+3: его 00:01 уже прошло
    sim.on_nap = lambda n: setattr(sim, "tz", UTC3) if mark and n == mark[0] + 36 else None
    got = await runs(sim, snap(sim, (0, 0), job), 3, lambda a, b: 0.0)
    assert near(got[1][0], datetime(2026, 10, 28, 0, 1, tzinfo=UTC5))
    changed = got[1][0] + timedelta(hours=3)
    assert timedelta(0) <= got[2][0] - changed <= timedelta(seconds=ticks.NAP_S) and got[2][1] == UTC3
    assert got[2][0] - got[1][0] <= timedelta(hours=24, seconds=300)


async def test_a_start_just_before_the_moment_gives_one_run_that_day():
    start = datetime(2026, 10, 28, 0, 0, 30, tzinfo=UTC3)
    sim = Sim(start, UTC3)
    got = await runs(sim, snap(sim), 2, lambda a, b: a)                           # догон через 30 с, сдвиг 0
    assert near(got[0][0], datetime(2026, 10, 28, 0, 1, tzinfo=UTC3))
    assert near(got[1][0], datetime(2026, 10, 29, 0, 1, tzinfo=UTC3))


async def test_a_clock_step_back_during_the_startup_delay_does_not_put_off_the_catch_up():
    sim = Sim(START, UTC3)
    slept: list[float] = []

    async def job(now: datetime, tz: tzinfo) -> None:
        sim.runs.append((now, tz))
        slept.append(sum(sim.naps))
    sim.on_nap = lambda n: setattr(sim, "t", sim.t - timedelta(hours=1)) if n == 1 else None
    await runs(sim, snap(sim, (30, 120), job), 1, lambda a, b: b)
    assert slept[0] <= 120


def again(stats: object) -> bool:
    return stats == "later"


@pytest.mark.parametrize("outcome", ["later", "ok"])
async def test_a_deferred_run_is_retried_once_after_10_to_30_minutes(outcome):
    sim = Sim(START, UTC3)
    asked: list[tuple[float, float]] = []

    def rnd(a: float, b: float) -> float:
        asked.append((a, b))
        return b

    async def job(now: datetime, tz: tzinfo) -> str:
        sim.runs.append((now, tz))
        return outcome if len(sim.runs) > 1 else "ok"                            # догон — без повтора
    daily = ticks.Daily("listsnap", (0, 1), 300, (0, 0), job, again=again, retry=(600, 1800))
    got = await runs(sim, daily, 4, rnd)
    first = datetime(2026, 10, 28, 0, 6, tzinfo=UTC3)
    assert near(got[1][0], first)
    if outcome == "later":
        # повтор тоже отложил — второго нет, дальше следующие сутки
        assert near(got[2][0], first + timedelta(seconds=1800)) and (600, 1800) in asked
        assert near(got[3][0], first + timedelta(days=1))
    else:
        assert near(got[2][0], first + timedelta(days=1)) and (600, 1800) not in asked


def test_the_snapshot_tick_retries_only_a_pass_that_deferred_work():
    from awgbot.bot import main
    daily = main._ticks(None, None, None, None)[0]                           # type: ignore[arg-type]
    assert daily.retry == (600.0, 1800.0) and daily.again is not None
    assert daily.again({"later": 2}) and not daily.again({"later": 0}) and not daily.again(None)


async def test_the_night_pass_takes_the_issued_first_with_a_silent_main_and_adds_what_it_put_off(monkeypatch):
    from awgbot.bot import issued, main
    from awgbot.bot.lists.msgs import heal
    asked, order = [], []

    async def panel(bot, place, *, silent=False):
        asked.append((bot, place, silent))

    async def sweep(bot, db, show, *, now, tz):
        order.append("issued")
        await show(bot, "place")
        return 2

    async def nightly(bot, db, **_):
        order.append("lists")
        return {"later": 1, "hide": 5}
    monkeypatch.setattr(issued, "sweep", sweep)
    monkeypatch.setattr(heal, "nightly", nightly)
    job = main._ticks("bot", "db", None, panel)[0].job                       # type: ignore[arg-type]
    assert await job(None, None) == {"later": 3, "hide": 5}                  # type: ignore[arg-type]
    assert order == ["issued", "lists"] and asked == [("bot", "place", True)]
