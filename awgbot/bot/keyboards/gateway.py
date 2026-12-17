"""Клавиатуры бота шлюза: панель."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import GwCB
from awgbot.render.panel import gateway as words


def gateway_panel_kb(*, transit: bool = False, broken: bool = False) -> InlineKeyboardMarkup:
    """Панель шлюза: [🩺 Здоровье] [🚑 Восстановить] (только при
    проблемах — иначе кнопка дублирует ту, что есть в «🩺 Здоровье») / [🔀 VPN-транзит] (когда включён) /
    [⚙️ Настройки]. Обновлений у шлюза нет — его обновляет сервер. Перечитать панель — ссылкой «обновлено … 🔄» в
    тексте, кнопки нет."""
    return ui.rows(
        [(words.HEALTH, GwCB(action="health")), (words.REPAIR, GwCB(action="reassert")) if broken else None],
        (words.TRANSIT, GwCB(action="lan")) if transit else None,
        (words.SETTINGS, GwCB(action="settings")))


__all__ = ["gateway_panel_kb"]
