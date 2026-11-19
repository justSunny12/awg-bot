"""_time.py — календарь копий: месяц и назначенный момент месячной копии в поясе показа установки.

Месяц копии — календарный, в поясе показа (`Conf.tz()`); моменты в базе — в поясе хранения (часы
ядра). Пояс не разобрать — пояс хранения.
"""
from __future__ import annotations

import calendar
from datetime import datetime

from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.backups.model import DAY, HOUR
from awgbot.agent.kernel.clock import STORE_TZ
from awgbot.common.clock import show_zone


def local_now(ctx: Ctx) -> datetime:
    return ctx.clock.now().astimezone(show_zone(ctx.conf.tz(), STORE_TZ))


def month_of(ctx: Ctx) -> str:
    """Месяц «сейчас» — «2026-11»."""
    return local_now(ctx).strftime("%Y-%m")


def planned_passed(ctx: Ctx) -> bool:
    """Назначенный момент месячной копии этого месяца (день, час из настроек; день короче месяца —
    последний день) уже прошёл: догон на старте работает только тогда — копия 15-го не уходит 3-го после
    перезапуска, а такт 15-го не пропускается."""
    now = local_now(ctx)
    last = calendar.monthrange(now.year, now.month)[1]
    planned = now.replace(day=max(1, min(int(ctx.conf.get(DAY)), last)), hour=max(0, min(int(ctx.conf.get(HOUR)), 23)),
                          minute=0, second=0, microsecond=0)
    return now >= planned


__all__ = ["local_now", "month_of", "planned_passed"]
