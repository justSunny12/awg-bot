"""cycles.py — кнопки-циклы и выбор из ряда."""

from __future__ import annotations

import logging
from aiogram import F
from aiogram.types import CallbackQuery
from awgbot.bot import texts
from awgbot.bot import ui
from awgbot.bot.callbacks import SetCB

log = logging.getLogger("awgbot.handlers.settings")
from ._router import router
from .render import _render, _shared

# ── выбор enum (расписание обновлений) ───────────────────────────────────────
_RT_MON_PICKS = {
    "probe": ("app.routing.probe_seconds", ("30", "45", "60")),
    "window": ("app.routing.failover.window_samples", ("5", "10", "20")),
    "avail": ("app.routing.failover.min_availability", ("25", "50", "75")),
}


# ── кнопки-циклы: значение переставляется на следующее из ряда ──────────────
_CYCLES = {
    "app.routing.probe_seconds": (30, 45, 60),
    "app.routing.failover.window_samples": (5, 10, 20),
    "app.routing.failover.min_availability": (25, 50, 75),
    "app.routing.lists_refresh_hours": (6, 12, 24),
}


def _next_in_cycle(key: str, current) -> object:
    from awgbot.bot.sections import next_in_cycle
    return next_in_cycle(_CYCLES[key], current)


@router.callback_query(SetCB.filter(F.act == "cycle"))
async def cycle(cb: CallbackQuery, callback_data: SetCB, services):
    """Цикл вместо ввода у ролевых разделов — параметры РФ-доступа; циклы общих
    разделов (почта, канал бэкапа, расписание проверки) — в sections. Значение
    читает и пишет модуль настроек агента."""
    from awgbot.bot.sections import conf
    if await _shared(cb, callback_data, services):
        return
    key = callback_data.key
    if key not in _CYCLES:
        await cb.answer(ui.Toast.stale, show_alert=True)
        return
    held = await conf.read(services, [key])
    new = _next_in_cycle(key, held.get(key, _CYCLES[key][0]))
    try:
        await conf.write(services, key, new)
    except conf.Invalid:
        await cb.answer(ui.Toast.stale, show_alert=True)
        return
    except conf.Unwritable as e:
        await cb.answer(ui.toast(e), show_alert=True)
        return
    await cb.answer(texts.cycle_toast(key, new))
    await _render(cb, callback_data.sec, services)


@router.callback_query(SetCB.filter(F.act == "pick"))
async def pick(cb: CallbackQuery, callback_data: SetCB, services):
    """Выбор из ряда у ролевых разделов: значение пишет модуль настроек агента."""
    from awgbot.bot.sections import conf
    if callback_data.sec == "rt" and callback_data.key == "lists":
        hours = callback_data.val
        if hours not in ("3", "6", "12", "24"):
            await cb.answer(ui.Toast.stale, show_alert=True)
            return
        try:
            await conf.write(services, "app.routing.lists_refresh_hours", int(hours))
        except conf.Invalid:
            await cb.answer(ui.Toast.stale, show_alert=True)
            return
        except conf.Unwritable as e:
            await cb.answer(ui.toast(e), show_alert=True)
            return
        await _render(cb, "rt_lists", services)
        await cb.answer()
        return
    if callback_data.sec == "rt" and callback_data.key in _RT_MON_PICKS:
        # мониторинг и резервирование: такт зонда, окно, порог — горячие ключи;
        # такт переставляет задачу планировщика сам (см. scheduler.HOT)
        setting, allowed = _RT_MON_PICKS[callback_data.key]
        if callback_data.val not in allowed:
            await cb.answer(ui.Toast.stale, show_alert=True)
            return
        try:
            await conf.write(services, setting, int(callback_data.val))
        except conf.Invalid:
            await cb.answer(ui.Toast.stale, show_alert=True)
            return
        except conf.Unwritable as e:
            await cb.answer(ui.toast(e), show_alert=True)
            return
        await _render(cb, "rt_mon", services)
        await cb.answer()
        return
    await _render(cb, callback_data.sec, services)
    await cb.answer()
