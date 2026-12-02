"""ticks.py — суточные такты бота (снимки и «Скрыть» после полуночи, имена аккаунтов) без планировщика.

Момент такта — ближайшие стенные `at` пояса показа плюс равномерный сдвиг `[0, spread_s]` только вперёд:
строго периодический запрос в Telegram в одну и ту же секунду выглядел бы маячком. Стенные — значит, в сутки
перехода времени такт идёт в те же 00:01 по часам пояса, а не через 24 часа от прошлого.

Ожидание — отрезками не длиннее `NAP_S` с пересчётом по стенным часам и поясу: часы хоста шагают (chrony на
узле без часов реального времени выставляет их уже после старта), пояс показа меняет администратор (бот
узнаёт об этом при новом привете, `main.py` `rezone`) — одним сном до момента такт ушёл бы не туда.

Один запуск за раз: следующий момент считается после конца запуска. Опоздавший (часы шагнули через момент,
запуск шёл дольше суток) не выбрасывается и не копится — один запуск, следующий — по расписанию. Упавший
запуск — строка журнала, такт живёт. Догон на старте — через `startup` секунд (случайно в отрезке; `(0, 0)` —
сразу): полночь могла пройти, пока бот стоял. Эти секунды отсчитывает сон, а не стенные часы: шаг часов назад
в них не откладывает догон на часы. Первое суточное ожидание считается от момента догона, а не от старта
процесса: старт за минуту до `at` иначе дал бы два прохода подряд.

Пояс показа не прочитался — такт идёт по прежнему (на старте — UTC, как `lists/msgs` `zone` без имени), строка
журнала — одна на серию отказов: упавшее чтение пояса не должно кончать такт навсегда.

Запуск, итог которого просит повтора (`again`: проход отложил часть работы — сеть, второй 429), повторяется один
раз через `retry` секунд сна той же задачей, до расчёта следующего момента: с суточным запуском повтор не
пересекается, второй повтор — уже следующие сутки.
"""
from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Final

log = logging.getLogger(__name__)

NAP_S: Final = 300.0               # с — самый длинный отрезок ожидания до пересчёта по часам и поясу

Job = Callable[[datetime, tzinfo], Awaitable[object]]     # (сейчас, пояс показа) → запуск такта


@dataclass(frozen=True)
class Daily:
    name: str                      # для журнала
    at: tuple[int, int]            # стенные (час, минута) пояса показа
    spread_s: float                # сдвиг вперёд — до стольких секунд
    startup: tuple[float, float]   # догон на старте через столько секунд; (0, 0) — сразу
    job: Job
    again: Callable[[object], bool] | None = None    # итог запуска → нужен ли один повтор; None — без повтора
    retry: tuple[float, float] = (600.0, 1800.0)     # повтор через столько секунд (случайно в отрезке)


def next_wall(after: datetime, tz: tzinfo, at: tuple[int, int]) -> datetime:
    """Ближайший момент строго после `after`, когда стенные часы пояса показывают `at`; ответ — в UTC: разность
    двух моментов одного пояса Python считает по стенным часам, и в сутки перехода времени она врала бы на час."""
    day = after.astimezone(tz).date()
    for _ in range(3):
        # стенные часы, а не «+24 часа»: в сутки перехода времени момент остаётся тем же по часам пояса
        moment = datetime(day.year, day.month, day.day, at[0], at[1], tzinfo=tz)
        if moment > after:
            return moment.astimezone(timezone.utc)
        day += timedelta(days=1)
    raise AssertionError("no wall moment within three days")


async def _nap(seconds: float, sleep: Callable[[float], Awaitable[None]]) -> None:
    """Сон на `seconds` отрезками: длительность считает сон, шаг стенных часов её не меняет."""
    left = seconds
    while left > 0:
        step = min(NAP_S, left)
        await sleep(step)
        left -= step


class _Zone:
    """Пояс показа с отказом: чтение упало — прежний пояс; строка журнала — на первый отказ серии."""

    def __init__(self, name: str, read: Callable[[], Awaitable[tzinfo]]) -> None:
        self.name, self.read = name, read
        self.last: tzinfo = timezone.utc
        self.failing = False

    async def __call__(self) -> tzinfo:
        try:
            self.last = await self.read()
        except asyncio.CancelledError:
            raise
        except Exception as e:                                   # noqa: BLE001 — такт идёт по прежнему поясу
            if not self.failing:
                log.warning("такт %s: пояс показа не прочитан (%s) — по прежнему", self.name, type(e).__name__)
            self.failing = True
            return self.last
        self.failing = False
        return self.last


async def _once(daily: Daily, now: Callable[[], datetime], tz: tzinfo) -> object:
    """Запуск; ответ — его итог, упавший — `None`."""
    try:
        return await daily.job(now(), tz)
    except asyncio.CancelledError:
        raise
    except Exception as e:                                       # noqa: BLE001 — такт живёт до следующего раза
        log.warning("такт %s не прошёл (%s)", daily.name, type(e).__name__)
        return None


async def _run(daily: Daily, now: Callable[[], datetime], tz: tzinfo, zone: _Zone,
               sleep: Callable[[float], Awaitable[None]], rnd: Callable[[float, float], float]) -> None:
    """Запуск в поясе `tz` и, если итог просит, один повтор через `retry` секунд сна — в поясе на тот момент."""
    got = await _once(daily, now, tz)
    if daily.again is None or not daily.again(got):
        return
    await _nap(rnd(*daily.retry), sleep)
    await _once(daily, now, await zone())


async def run(daily: Daily, *, zone: Callable[[], Awaitable[tzinfo]], now: Callable[[], datetime],
              sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
              rnd: Callable[[float, float], float] = random.uniform) -> None:
    """Такт до отмены задачи. `zone` — пояс показа сейчас, `now` — стенные часы (момент с поясом), `sleep` —
    ожидание, `rnd` — равномерный сдвиг."""
    read = _Zone(daily.name, zone)
    lo, hi = daily.startup
    if hi > 0:
        await _nap(rnd(lo, hi), sleep)
    ref = now()
    await _run(daily, now, await read(), read, sleep, rnd)
    while True:
        tz = await read()
        shift = timedelta(seconds=rnd(0, daily.spread_s))
        base = next_wall(ref, tz, daily.at)
        while True:
            seen = await read()
            if seen != tz:
                # пояс сменился во время ожидания — тот же сдвиг от стенных `at` нового пояса
                tz, base = seen, next_wall(ref, seen, daily.at)
            left = (base + shift - now()).total_seconds()
            if left <= 0:
                break
            await sleep(min(NAP_S, left))
        await _run(daily, now, tz, read, sleep, rnd)
        # следующий — после этого момента и после конца запуска: часы, шагнувшие назад, не повторят его, а
        # шагнувшие вперёд на дни дадут один запуск, а не по одному за каждые пропущенные сутки
        ref = max(base, now())


__all__ = ["NAP_S", "Daily", "Job", "next_wall", "run"]
