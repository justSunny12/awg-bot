"""broadcast/ — раздел «Объявление» администратора: адресаты, дни продления, текст с картинками, рассылка и отчёт.
"""
from __future__ import annotations

from aiogram import Router

from awgbot.bot.filters import RoleFilter
from awgbot.bot.middleware import ADMIN


def make_router() -> Router:
    router = Router(name="admin.broadcast")
    router.message.filter(RoleFilter(ADMIN))
    router.callback_query.filter(RoleFilter(ADMIN))
    return router


__all__ = ["make_router"]
