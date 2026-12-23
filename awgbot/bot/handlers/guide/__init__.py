"""guide/ — раздел «❓ Как подключить» пользователя и гостя: шаги платформ и подключение устройства внутри гайда. Раздел
двух ролей, поэтому лежит не под ролью.
"""
from __future__ import annotations

from aiogram import Router

from awgbot.bot.filters import RoleFilter
from awgbot.bot.middleware import CLIENT, INVITED


def make_router() -> Router:
    router = Router(name="guide")
    router.message.filter(RoleFilter(CLIENT, INVITED))
    router.callback_query.filter(RoleFilter(CLIENT, INVITED))
    return router


__all__ = ["make_router"]
