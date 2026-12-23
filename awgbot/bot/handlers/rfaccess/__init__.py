"""rfaccess/ — раздел «РФ-доступ» профиля у трёх ролей: отметки устройств и свои сайты. Профиль — аргумент: свой — любому,
чужой — администратору, это решает правило операции, а не раздел.
"""
from __future__ import annotations

from aiogram import Router

from awgbot.bot.filters import RoleFilter
from awgbot.bot.middleware import ADMIN, CLIENT, INVITED


def make_router() -> Router:
    router = Router(name="rfaccess")
    router.message.filter(RoleFilter(ADMIN, CLIENT, INVITED))
    router.callback_query.filter(RoleFilter(ADMIN, CLIENT, INVITED))
    return router


__all__ = ["make_router"]
