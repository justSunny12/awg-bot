"""devices/ — раздел «📱 Устройства» пользователя и гостя: выдача настроек, списки своих и переданных, карточка,
блокировка своей кнопкой и её снятие, удаление; имя, лимит, передача другу и добавление. Слова и клавиатуры
(`render/devices/`, `keyboards/devices/`) общие с администратором.

Фильтр ролей — на узле: экраны раздела у пользователя и гостя одни, чего у гостя нет (свой список мест, имя, лимит,
передача, добавление) — кнопок этого у него нет, а чьё устройство и что с ним можно, решает агент по владению.
"""
from __future__ import annotations

from aiogram import Router

from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers.client.devices import block, card, delete, edit, gen, listing, new, transfer
from awgbot.bot.middleware import CLIENT, INVITED


def make_router() -> Router:
    router = Router(name="client.devices")
    router.message.filter(RoleFilter(CLIENT, INVITED))
    router.callback_query.filter(RoleFilter(CLIENT, INVITED))
    for part in (gen, listing, card, block, delete, edit, transfer, new):
        router.include_router(part.make_router())
    return router


__all__ = ["make_router"]
