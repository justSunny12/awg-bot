"""alive.py — отметка жизни для сторожа обновления: первый ответ Telegram на опрос.

Сторож обновления при включённом адаптере Telegram ждёт, что новый процесс бота дошёл до опроса: `getMe` на
старте не в счёт — процесс, ответивший на него, ещё может до опроса не дойти. Отметку ставит агент вызовом
`updates.alive("telegram")` от имени цикла бота; без неё каждое обновление откатывается.

Отказ `getUpdates` (сеть, 401) — исключение запроса, отметки нет. Отметка уходит своей задачей после удачного
ответа: ответ опроса её не ждёт — агент, которого нет (перезапуск), не держит разбор обновлений окно
переподключения. Пока она в пути, вторая не идёт. Агент не принял вызов — повтор на следующем ответе опроса,
строка журнала — раз на причину (отказ на каждом ответе раз в 50 с иначе затопил бы журнал); принял —
больше не зовётся до конца процесса.
"""
from __future__ import annotations

import asyncio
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
        self._flight: asyncio.Task[None] | None = None
        self._said: set[str] = set()                             # причины отказа, уже названные в журнале

    @property
    def in_flight(self) -> bool:
        """Отметка в пути: вызов агента ещё не ответил."""
        return self._flight is not None

    async def __call__(self, make_request: NextRequestMiddlewareType[TelegramType], bot: Bot,
                       method: TelegramMethod[TelegramType]) -> Response[TelegramType]:
        result = await make_request(bot, method)
        if not self.done and self._flight is None and isinstance(method, GetUpdates):
            self._flight = asyncio.ensure_future(self._mark())
        return result

    async def _mark(self) -> None:
        try:
            with acting(SELF):
                await self._updates.alive(REASON)
            self.done = True
        except Exception as e:                                   # noqa: BLE001 — повтор на следующем ответе
            why = e.name if isinstance(e, RemoteError) else type(e).__name__
            if why not in self._said:
                self._said.add(why)
                log.warning("отметка жизни агенту не ушла (%s) — повторю на следующем ответе Telegram", why)
            return
        finally:
            self._flight = None
        log.info("Telegram ответил на опрос — отметка жизни передана агенту")

    async def close(self) -> None:
        """Снять отметку в пути: процесс останавливается, соединение с агентом сейчас закроется."""
        flight = self._flight
        if flight is not None:
            flight.cancel()
            await asyncio.gather(flight, return_exceptions=True)


__all__ = ["Alive", "REASON"]
