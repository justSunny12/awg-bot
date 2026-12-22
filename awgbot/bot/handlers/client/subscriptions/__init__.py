"""subscriptions/ — раздел «💳 Подписка» пользователя: экран подписки, пауза, её снятие, отсрочка из уведомления.

Форма раздела — как у разделов администратора (`handlers/admin/profiles`): чтения пачкой, действие человека чата,
экран после действия, слова `render`. Профиль — всегда свой, из ответа входа (`Who.profile`): номер в кнопке бывает из
чужого или прежнего сообщения. Решений о предмете нет: можно ли поставить или снять паузу — `Sub.can_pause`,
`Sub.can_resume` и отказы операций с кодом.

Раздел — только у пользователя: фильтр роли стоит на сообщениях и нажатиях узла.
"""
from __future__ import annotations

from aiogram import Router

from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers.client.subscriptions import card, grace, pause, resume
from awgbot.bot.middleware import CLIENT


def make_router() -> Router:
    router = Router(name="client.subscriptions")
    router.message.filter(RoleFilter(CLIENT))
    router.callback_query.filter(RoleFilter(CLIENT))
    for part in (card, pause, resume, grace):
        router.include_router(part.make_router())
    return router


__all__ = ["make_router"]
