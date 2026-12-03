"""Клавиатуры экрана «✏️ Изменить» профиля: что править, «🗑 Удалить профиль» и «⬅️ Назад» в карточку; пресеты
лимита устройств и трафика с тумблером «уведомить пользователя» первым рядом и «⬅️ Назад» на экран правки."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.keyboards.presets import DEVS_PRESETS, TRAFFIC_PRESETS, presets_kb
from awgbot.render.profiles import edit as words
from awgbot.render.profiles import terms


def client_edit_kb(profile: int) -> InlineKeyboardMarkup:
    return ui.rows(
        [(words.EDIT_NAME, ClientCB(action="edit_name", client_id=profile)),
         (terms.EDIT_PERIOD, ClientCB(action="edit_period", client_id=profile))],
        [(words.EDIT_DEVICES, ClientCB(action="edit_limit", client_id=profile)),
         (words.EDIT_TRAFFIC, ClientCB(action="edit_traffic", client_id=profile))],
        (words.DELETE, ClientCB(action="delete", client_id=profile)),
        ui.back(ClientCB(action="open", client_id=profile)))


def devs_limit_kb(profile: int, notify: bool = True) -> InlineKeyboardMarkup:
    return presets_kb("cli_devs", profile, DEVS_PRESETS, ClientCB(action="edit", client_id=profile), notify)


def traffic_limit_kb(profile: int, notify: bool = True) -> InlineKeyboardMarkup:
    return presets_kb("cli_traffic", profile, TRAFFIC_PRESETS, ClientCB(action="edit", client_id=profile), notify)


__all__ = ["client_edit_kb", "devs_limit_kb", "traffic_limit_kb"]
