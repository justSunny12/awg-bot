"""_time.py — календарь модуля traffic: месяц и его границы в поясе показа установки.

Месяц сброса и «до 1-го числа» в словах — календарные, в поясе показа (`Conf.tz()`); моменты в базе —
в поясе хранения (часы ядра). Пояс не разобрать — пояс хранения.
"""
from __future__ import annotations

import calendar
from datetime import datetime, timedelta

from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.conf import Conf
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


def month_end(clock: Clock, conf: Conf) -> Moment:
    """1-е число следующего месяца, полночь в поясе показа: до него закрыт доступ по пределу и до
    него действует добавка."""
    n = local_now(clock, conf)
    year, month = (n.year + 1, 1) if n.month == 12 else (n.year, n.month + 1)
    return clock.moment(datetime(year, month, 1, tzinfo=n.tzinfo))


def planned_passed(clock: Clock, conf: Conf, day: int, hour: int) -> bool:
    """Назначенный момент сброса этого месяца (день короче месяца — последний день) уже прошёл:
    догон работает только тогда, а такт по расписанию своего момента не пропускает."""
    now = local_now(clock, conf)
    last = calendar.monthrange(now.year, now.month)[1]
    planned = now.replace(day=max(1, min(int(day), last)), hour=max(0, min(int(hour), 23)), minute=0, second=0,
                          microsecond=0)
    return now >= planned


def unix(clock: Clock, moment: str) -> int:
    return int(clock.parse(moment).timestamp())


def moment_of(clock: Clock, at: int) -> Moment:
    return clock.moment(datetime.fromtimestamp(int(at), STORE_TZ))


__all__ = ["closed_month", "local_now", "moment_of", "month_end", "month_of", "planned_passed", "unix"]
