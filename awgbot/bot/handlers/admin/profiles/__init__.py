"""profiles/ — раздел «👥 Профили» администратора сервера: список, карточка профиля и правка его условий.

Форма раздела: обработчик разбирает нажатие или ввод, читает агента пачкой, зовёт не больше одного действия на
обновление (актор — человек чата, его ставит вход), читает экран после действия и показывает слова `render`.
Решений о предмете здесь нет: можно ли продлить, снять паузу или удалить — отказ операции с кодом, который раздел
переводит в слова (`errors.refused`); прочие отказы — словами входа. Уведомления людям о правке выпускает агент
событиями — раздел писем и сообщений другим не шлёт.

Раздел — только у администратора сервера: фильтр роли стоит на сообщениях и нажатиях узла, маршрутизаторы модулей
— внутри по порядку. Фабрика: в одном процессе (тесты) строятся оба диспетчера.
"""
from __future__ import annotations

from aiogram import Router

from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers.admin.profiles import (block, card, create, delete, edit, expiring, extend, invite, listing,
                                                online, period, resume)
from awgbot.bot.middleware import ADMIN


def make_router() -> Router:
    router = Router(name="admin.profiles")
    router.message.filter(RoleFilter(ADMIN))
    router.callback_query.filter(RoleFilter(ADMIN))
    router.include_router(listing.make_router())
    router.include_router(card.make_router())
    router.include_router(edit.make_router())
    router.include_router(period.make_router())
    router.include_router(extend.make_router())
    for part in (online, expiring, resume, create, invite, delete, block):
        router.include_router(part.make_router())
    return router


__all__ = ["make_router"]
