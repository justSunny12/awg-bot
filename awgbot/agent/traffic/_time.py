"""_time.py — календарь модуля traffic: месяц и его границы в поясе показа установки.

Месяц сброса — календарный, в поясе показа (`Conf.tz()`); «до какого числа» в словах — назначенный сброс
(день и час из настроек), а не 1-е число; моменты в базе — в поясе хранения (часы ядра). Пояс не разобрать —
пояс хранения.
"""
from __future__ import annotations

import calendar
from datetime import datetime, timedelta

from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.traffic.model import RESET_DAY, RESET_HOUR
from awgbot.common.clock import show_zone
from awgbot.proto.types import Moment


def local_now(clock: Clock, conf: Conf) -> datetime:
    return clock.now().astimezone(show_zone(conf.tz(), STORE_TZ))


def month_of(clock: Clock, conf: Conf) -> str:
    """Месяц «сейчас» — «2026-11»."""
    return local_now(clock, conf).strftime("%Y-%m")


def closed_month(clock: Clock, conf: Conf) -> str:
    """Месяц, который закрывает сброс «сейчас», — прошлый календарный."""
    return (local_now(clock, conf).replace(day=1) - timedelta(days=1)).strftime("%Y-%m")


def _planned(at: datetime, day: int, hour: int) -> datetime:
    """Назначенный момент сброса месяца `at` (день короче месяца — последний день)."""
    last = calendar.monthrange(at.year, at.month)[1]
    return at.replace(day=max(1, min(int(day), last)), hour=max(0, min(int(hour), 23)), minute=0, second=0,
                      microsecond=0)


def next_reset(clock: Clock, conf: Conf) -> Moment:
    """Ближайший назначенный сброс в поясе показа: до него закрыт доступ по пределу и до него действует
    добавка. При сбросе 1-го в полночь — 1-е число следующего месяца."""
    n = local_now(clock, conf)
    day, hour = int(conf.get(RESET_DAY)), int(conf.get(RESET_HOUR))
    at = _planned(n, day, hour)
    if at <= n:
        year, month = (n.year + 1, 1) if n.month == 12 else (n.year, n.month + 1)
        at = _planned(datetime(year, month, 1, tzinfo=n.tzinfo), day, hour)
    return clock.moment(at)


def planned_passed(clock: Clock, conf: Conf, day: int, hour: int) -> bool:
    """Назначенный момент сброса этого месяца уже прошёл: догон работает только тогда, а такт по
    расписанию своего момента не пропускает."""
    now = local_now(clock, conf)
    return now >= _planned(now, day, hour)


def unix(clock: Clock, moment: str) -> int:
    return int(clock.parse(moment).timestamp())


def moment_of(clock: Clock, at: int) -> Moment:
    return clock.moment(datetime.fromtimestamp(int(at), STORE_TZ))


__all__ = ["closed_month", "local_now", "moment_of", "month_of", "next_reset", "planned_passed", "unix"]
