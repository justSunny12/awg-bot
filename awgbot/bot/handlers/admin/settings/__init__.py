"""settings/ — «⚙️ Настройки» администратора сервера: корень и разделы.

Раздел объявляет себя модулем экрана (`bot/settings/section.py`): чтения, строки, тумблеры, поля ввода; открыть,
переключить и записать введённое умеет один набор обработчиков на все разделы (`values.py`). Своё нажатие, которое не
тумблер и не ввод, раздел разбирает сам — модулем со своим `make_router`.

Раздел — только у администратора сервера: фильтр роли стоит на сообщениях и нажатиях узла. Фабрика: в одном процессе
(тесты) строятся несколько диспетчеров.
"""
from __future__ import annotations

from aiogram import Router

from awgbot.bot.filters import RoleFilter
# разделы без своих нажатий: объявляют себя импортом
from awgbot.bot.handlers.admin.settings import backup, events, monitor, notify, root, server, subs  # noqa: F401
from awgbot.bot.handlers.admin.settings import (
    backup_now,
    backup_phrase,
    fw,
    mail,
    mailsetup,
    move,
    move_acts,
    move_lists,
    resolver,
    restore,
    service,
    updates,
    updates_acts,
    values,
)
from awgbot.bot.middleware import ADMIN


def make_router() -> Router:
    router = Router(name="admin.settings")
    router.message.filter(RoleFilter(ADMIN))
    router.callback_query.filter(RoleFilter(ADMIN))
    for part in (
            values,
            resolver,
            mail,
            mailsetup,
            backup_phrase,
            move,
            move_acts,
            move_lists,
            service,
            fw,
            restore,
            backup_now,
            updates,
            updates_acts,
    ):
        router.include_router(part.make_router())
    return router


__all__ = ["make_router"]
