"""devices/ — раздел «📱 Устройства» пользователя и гостя: списки своих и переданных, карточка, выдача, имя, лимит,
передача другу, блокировка и удаление. Слова и клавиатуры (`render/devices/`, `keyboards/devices/`) общие с
администратором; чего у гостя нет (свой список, имя, лимит, передача), закрывает фильтр роли модуля.
"""
from __future__ import annotations

from aiogram import Router

from awgbot.bot.filters import RoleFilter
from awgbot.bot.middleware import CLIENT, INVITED


def make_router() -> Router:
    router = Router(name="client.devices")
    router.message.filter(RoleFilter(CLIENT, INVITED))
    router.callback_query.filter(RoleFilter(CLIENT, INVITED))
    return router


__all__ = ["make_router"]
