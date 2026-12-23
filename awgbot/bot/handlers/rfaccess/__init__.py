"""rfaccess/ — раздел «РФ-доступ» профиля у трёх ролей: отметки устройств и свои сайты. Профиль — аргумент: свой — любому,
чужой — администратору, это решает правило операции, а не раздел.

Экраны одни у всех ролей; роль решает только, чей профиль на экране (`common.profile_of`), слова закрытого раздела
(администратору — причина, прочим — без неё) и выход панели («⬅️ Назад» в карточку чужого профиля, иначе
«⬅️ В меню» своей главной). Виды реестра регистрируются с ролью — у каждой из трёх.
"""
from __future__ import annotations

from aiogram import Router

from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers.rfaccess import add, clear, panel, sites
from awgbot.bot.middleware import ADMIN, CLIENT, INVITED


def make_router() -> Router:
    router = Router(name="rfaccess")
    router.message.filter(RoleFilter(ADMIN, CLIENT, INVITED))
    router.callback_query.filter(RoleFilter(ADMIN, CLIENT, INVITED))
    for part in (panel, sites, add, clear):
        router.include_router(part.make_router())
    return router


__all__ = ["make_router"]
