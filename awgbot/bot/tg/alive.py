"""alive.py — что опрос Telegram говорит о жизни бота: отметка жизни сторожу обновления и связь с Telegram агенту.

Отметка жизни. Сторож обновления при включённом адаптере Telegram ждёт, что новый процесс бота дошёл до опроса:
`getMe` на старте не в счёт — процесс, ответивший на него, ещё может до опроса не дойти. Отметку ставит агент
вызовом `updates.alive("telegram")` от имени цикла бота; без неё каждое обновление откатывается. Отказ
`getUpdates` (сеть, 401) — исключение запроса, отметки нет. Отметка уходит своей задачей после удачного ответа:
ответ опроса её не ждёт — агент, которого нет (перезапуск), не держит разбор обновлений окно переподключения. Пока
она в пути, вторая не идёт. Агент не принял вызов — повтор на следующем ответе опроса, строка журнала — раз на
причину (отказ на каждом ответе раз в 50 с иначе затопил бы журнал); принял — больше не зовётся до конца процесса.

Связь с Telegram. Агент спрашивает бота «кто ты» (`Port.identity`) при привете и тактом монитора шлюза; ответ —
последнее, что бот знает о Telegram, а знает он это по опросу. Здесь — только смены: Telegram не принял токен
(401, 404) — `refused`; `UNREACHABLE_STREAK` сетевых неудач подряд (сеть, срок, ответ 5xx) — `unreachable`; первый
удачный ответ, когда последнее слово — не «на связи», — `getMe` своего токена ещё раз (`api.ask`: кто бот — для
итога положенного токена у агента) своей задачей, его итог — новое слово. Одинаковое слово подряд не
повторяется, строка журнала — одна на смену. Прочие отказы опроса (409, 429, 400) — Telegram ответил, но ни
«не принял», ни «не ответил» это не значит: слово и счёт неудач не меняются.
"""
from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, Final

from aiogram.client.session.middlewares.base import BaseRequestMiddleware, NextRequestMiddlewareType
from aiogram.exceptions import TelegramNetworkError, TelegramNotFound, TelegramServerError, TelegramUnauthorizedError
from aiogram.methods import GetUpdates, Response, TelegramMethod
from aiogram.methods.base import TelegramType

from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.updates import api as updates_api
from awgbot.bot.agent import SELF, Link, acting
from awgbot.bot.api import Port, ask
from awgbot.proto.errors import RemoteError

if TYPE_CHECKING:
    from aiogram import Bot

log = logging.getLogger("awgbot.bot.tg")

REASON: Final = "telegram"
# Одна-две сетевые неудачи опроса подряд — обычный обрыв длинного соединения (NAT, перезапуск аплинка), aiogram сам
# переспрашивает через секунды; три подряд — Telegram с хоста действительно не отвечает
UNREACHABLE_STREAK: Final = 3

_REFUSED: Final = (TelegramUnauthorizedError, TelegramNotFound)      # Telegram ответил и токен не принял
_SILENT: Final = (TelegramNetworkError, TelegramServerError)         # Telegram не ответил


def _polls(method: object) -> bool:
    """Запрос — опрос (`getUpdates`); проверкой без сужения типа: запрос уходит дальше тем же, каким пришёл."""
    return isinstance(method, GetUpdates)


def _word(info: AdapterInfo) -> str:
    return "ok" if info.ok else (info.why or "unreachable")


class Alive(BaseRequestMiddleware):
    """Посредник запросов сессии бота: первый удачный ответ на `getUpdates` — отметка жизни агенту; смены связи с
    Telegram — порту интерфейса (`port.named`)."""

    def __init__(self, link: Link, port: Port) -> None:
        self._updates: Final[Any] = link.of(updates_api.Api, "updates")
        self._port: Final = port
        self.done = False
        self._flight: asyncio.Task[None] | None = None
        self._asking: asyncio.Task[None] | None = None
        self._said: set[str] = set()                             # причины отказа, уже названные в журнале
        self._fails = 0                                          # сетевых неудач опроса подряд

    @property
    def in_flight(self) -> bool:
        """Отметка в пути: вызов агента ещё не ответил."""
        return self._flight is not None

    @property
    def asking(self) -> bool:
        """Переспрос `getMe` после возврата связи в пути."""
        return self._asking is not None

    async def __call__(self, make_request: NextRequestMiddlewareType[TelegramType], bot: Bot,
                       method: TelegramMethod[TelegramType]) -> Response[TelegramType]:
        if not _polls(method):
            return await make_request(bot, method)
        try:
            result = await make_request(bot, method)
        except _REFUSED:
            self._fails = 0
            self._tell(AdapterInfo(provider="telegram", bot_id=None, username="", name="", ok=False, why="refused"))
            raise
        except _SILENT:
            self._fails += 1
            if self._fails >= UNREACHABLE_STREAK:
                self._tell(AdapterInfo(provider="telegram", bot_id=None, username="", name="", ok=False,
                                       why="unreachable"))
            raise
        self._fails = 0
        if not self._port.identity().ok and self._asking is None:
            self._asking = asyncio.ensure_future(self._ask(bot))
        if not self.done and self._flight is None:
            self._flight = asyncio.ensure_future(self._mark())
        return result

    def _tell(self, info: AdapterInfo) -> None:
        """Новое слово о Telegram — порту; то же, что последнее, не повторяется."""
        if _word(info) == _word(self._port.identity()):
            return
        self._port.named(info)
        word = _word(info)
        if word == "ok":
            log.info("Telegram на связи — бот @%s", info.username)
        elif word == "refused":
            log.warning("Telegram не принял токен бота")
        else:
            log.warning("Telegram не отвечает на опрос %d раз подряд", self._fails)

    async def _ask(self, bot: Bot) -> None:
        try:
            self._tell(await ask(bot))
        finally:
            self._asking = None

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
        """Снять отметку и переспрос в пути: процесс останавливается, соединение с агентом сейчас закроется."""
        for task in (self._flight, self._asking):
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


__all__ = ["Alive", "REASON", "UNREACHABLE_STREAK"]
