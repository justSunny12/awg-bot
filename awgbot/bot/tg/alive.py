"""alive.py — отметка жизни для сторожа обновления: первый ответ Telegram на опрос.

Сторож обновления при включённом адаптере Telegram ждёт, что новый процесс бота дошёл до опроса: `getMe` на
старте не в счёт — процесс, ответивший на него, ещё может до опроса не дойти. Отметку ставит агент вызовом
`updates.alive("telegram")` от имени цикла бота; без неё каждое обновление откатывается.

Отказ `getUpdates` (сеть, 401) — исключение запроса, отметки нет. Агент не принял вызов — строка журнала и
повтор на следующем ответе опроса; принял — больше не зовётся до конца процесса. Вызов ждёт ответа агента
прямо в запросе опроса: обновления этого ответа разбираются после — так отметка не обгоняет свой ответ и не
идёт второй раз, пока первая в пути.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Final

from aiogram.client.session.middlewares.base import BaseRequestMiddleware, NextRequestMiddlewareType
from aiogram.methods import GetUpdates, Response, TelegramMethod
from aiogram.methods.base import TelegramType

from awgbot.agent.updates import api as updates_api
from awgbot.bot.agent import SELF, Link, acting
from awgbot.proto.errors import RemoteError

if TYPE_CHECKING:
    from aiogram import Bot

log = logging.getLogger("awgbot.bot.tg")

REASON: Final = "telegram"


class Alive(BaseRequestMiddleware):
    """Посредник запросов сессии бота: первый удачный ответ на `getUpdates` — отметка жизни агенту."""

    def __init__(self, link: Link) -> None:
        self._updates: Final[Any] = link.of(updates_api.Api, "updates")
        self.done = False

    async def __call__(self, make_request: NextRequestMiddlewareType[TelegramType], bot: Bot,
                       method: TelegramMethod[TelegramType]) -> Response[TelegramType]:
        result = await make_request(bot, method)
        if not self.done and isinstance(method, GetUpdates):
            await self._mark()
        return result

    async def _mark(self) -> None:
        try:
            with acting(SELF):
                await self._updates.alive(REASON)
        except Exception as e:                                   # noqa: BLE001 — повтор на следующем ответе
            why = e.name if isinstance(e, RemoteError) else type(e).__name__
            log.warning("отметка жизни агенту не ушла (%s) — повторю на следующем ответе Telegram", why)
            return
        self.done = True
        log.info("Telegram ответил на опрос — отметка жизни передана агенту")


__all__ = ["Alive", "REASON"]
