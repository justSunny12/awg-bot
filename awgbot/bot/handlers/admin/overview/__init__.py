"""overview/ — обзорные экраны администратора сервера: «📶 Онлайн», «📊 Трафик» за месяц и трафик профиля,
«🚚 Переезд» и переезд профиля, что нового в доступной версии. Входы — ссылки главной и карточек (`/start online`, `traffic`, `traffic-<n>`,
`migration`, `migration-<n>`), кнопки листания и «⬅️ Назад» этих экранов, кнопки прежней версии под старыми
сообщениями.

Экраны только читают: действий агента здесь нет. Кто на связи, кто переехал и чей трафик — ответы агента
(`traffic.online`, `migration.members`, `.progress`, `traffic.months`, `.month_total`); бот считает только показ —
порядок, отбор пустых строк, страницы. Отказ чтения — словами входа, а не экраном с нулями: пустой обзор при
недоступном агенте сказал бы «никого нет».

Раздел — только у администратора сервера: фильтр роли стоит на сообщениях и нажатиях узла. Фабрика: в одном
процессе (тесты) строятся оба диспетчера.
"""
from __future__ import annotations

from aiogram import Router

from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers.admin.overview import changes  # noqa: F401 — вид реестра: открывает его только дверь
from awgbot.bot.handlers.admin.overview import migration, migration_of, online, traffic, traffic_of
from awgbot.bot.middleware import ADMIN


def make_router() -> Router:
    router = Router(name="admin.overview")
    router.message.filter(RoleFilter(ADMIN))
    router.callback_query.filter(RoleFilter(ADMIN))
    for part in (online, traffic, traffic_of, migration, migration_of):
        router.include_router(part.make_router())
    return router


__all__ = ["make_router"]
