"""devices/ — раздел «Устройства и выдача» администратора сервера: свои устройства, устройства профиля и без
профиля, карточка устройства, выдача конфига и действия над устройством.

Форма раздела — та же, что у профилей: обработчик разбирает нажатие или ввод, читает агента пачкой, зовёт не больше
одного действия на обновление (актор — человек чата, его ставит вход) и показывает слова `render`. Решений о предмете
здесь нет: можно ли удалить, перенести или выдать — отказ операции с кодом, который раздел переводит в слова
(`errors.refused`); прочие отказы — словами входа. Слова и клавиатуры раздела (`render/devices/`,
`keyboards/devices/`) общие у ролей; обработчики — свои у роли.

Раздел — только у администратора сервера: фильтр роли стоит на сообщениях и нажатиях узла, маршрутизаторы модулей
— внутри по порядку. Фабрика: в одном процессе (тесты) строятся оба диспетчера.
"""
from __future__ import annotations

from aiogram import Router

from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers.admin.devices import block, card, delete, edit, gen, mine, new, of_profile, transfer, unassigned
from awgbot.bot.middleware import ADMIN


def make_router() -> Router:
    router = Router(name="admin.devices")
    router.message.filter(RoleFilter(ADMIN))
    router.callback_query.filter(RoleFilter(ADMIN))
    for part in (gen, mine, of_profile, unassigned, card, block, delete, edit, transfer, new):
        router.include_router(part.make_router())
    return router


__all__ = ["make_router"]
