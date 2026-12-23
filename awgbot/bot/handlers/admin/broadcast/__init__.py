"""broadcast/ — раздел «Объявление» администратора: адресаты, дни продления, текст с картинками, рассылка и отчёт.

Шаги: `targets` — адресаты и тумблер продления; `days` — на сколько дней; `draft` — приём черновика и превью;
`send` — начисление, рассылка, отчёт; `cancel` — выход на любом шаге. Черновик — данные диалога (`common`).
"""
from __future__ import annotations

from aiogram import Router

from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers.admin.broadcast import cancel, days, draft, send, targets
from awgbot.bot.middleware import ADMIN


def make_router() -> Router:
    router = Router(name="admin.broadcast")
    router.message.filter(RoleFilter(ADMIN))
    router.callback_query.filter(RoleFilter(ADMIN))
    for part in (targets, days, draft, send, cancel):
        router.include_router(part.make_router())
    return router


__all__ = ["make_router"]
