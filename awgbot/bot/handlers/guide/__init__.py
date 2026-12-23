"""guide/ — раздел «❓ Как подключить» пользователя и гостя: шаги платформ и подключение устройства внутри гайда. Раздел
двух ролей, поэтому лежит не под ролью.

Шаг гайда — по кнопке (`GuideCB`): какой гайд, номер шага, у подключения — номер устройства и способ выдачи; в памяти
диалога шагов нет, и шаг переживает перезапуск. Единственный диалог раздела — приглашение к имени нового устройства
(только у пользователя: гость устройств не заводит, его старая кнопка заведения — устаревшая).
"""
from __future__ import annotations

from aiogram import Router

from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers.guide import add, help, pick, setup, steps
from awgbot.bot.middleware import CLIENT, INVITED


def make_router() -> Router:
    router = Router(name="guide")
    router.message.filter(RoleFilter(CLIENT, INVITED))
    router.callback_query.filter(RoleFilter(CLIENT, INVITED))
    for part in (help, steps, pick, setup, add):
        router.include_router(part.make_router())
    return router


__all__ = ["make_router"]
