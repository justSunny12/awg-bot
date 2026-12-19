"""alive.py — что опрос Telegram говорит о жизни бота: отметка жизни сторожу обновления и связь с Telegram агенту.

Отметка жизни. Сторож обновления при включённом адаптере Telegram ждёт, что новый процесс бота дошёл до опроса:
`getMe` на старте не в счёт — процесс, ответивший на него, ещё может до опроса не дойти. Отметку ставит агент
вызовом `updates.alive("telegram")` от имени цикла бота; без неё каждое обновление откатывается. Отказ
`getUpdates` (сеть, 401) — исключение запроса, отметки нет. Отметка уходит своей задачей после удачного ответа:
ответ опроса её не ждёт — агент, которого нет (перезапуск), не держит разбор обновлений окно переподключения. Пока
она в пути, вторая не идёт. Агент не принял вызов — повтор на следующем ответе опроса, строка журнала — раз на
причину (отказ на каждом ответе раз в 50 с иначе затопил бы журнал); принял — больше не зовётся до конца процесса.

Связь с Telegram. Агент спрашивает бота «кто ты» (`UiPort.identity`) при привете и своим тактом (`channels.telegram.ask`); ответ —
последнее, что бот знает о Telegram, а знает он это по запросам своего токена. Здесь — только смены: Telegram не
принял токен (401, 404 на любой запрос, в том числе на `getMe`, которым диспетчер поднимает опрос) — `refused`;
`UNREACHABLE_STREAK` сетевых неудач опроса подряд (сеть, срок, ответ 5xx, ответ фронта не JSON) — `unreachable`.
Удачный `getMe`, когда последнее слово — не «на связи», — сразу `ok` с этим ботом. Удачный ответ опроса, когда
слово — не «на связи» (связь вернулась после обрыва), — `ok` с ботом из `api.ask` своей задачей: кто бот — для
итога смены токена у агента; aiogram помнит ответ `getMe` в боте (опрос без него не поднимается), так что в
сеть этот вопрос не ходит. Одинаковое слово подряд не повторяется, строка журнала — одна на смену. Прочие отказы
(409, 429, 400) — Telegram ответил, но ни «не принял», ни «не ответил» это не значит: слово не меняется, а счёт
неудач, как и на любом ответе Telegram, сбрасывается — обрывы, разделённые ответом, в «не отвечает» не копятся.
"""
from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, Final

from aiogram.client.session.middlewares.base import BaseRequestMiddleware, NextRequestMiddlewareType
from aiogram.exceptions import (ClientDecodeError, TelegramAPIError, TelegramNetworkError, TelegramNotFound,
                                TelegramServerError, TelegramUnauthorizedError)
from aiogram.methods import GetMe, GetUpdates, Response, TelegramMethod
from aiogram.methods.base import TelegramType
from aiogram.types import BotFullInfo

from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.updates import api as updates_api
from awgbot.bot.agent import SELF, Link, acting
from awgbot.bot.api import UiPort, ask
from awgbot.proto.errors import RemoteError

if TYPE_CHECKING:
    from aiogram import Bot

log = logging.getLogger("awgbot.bot.tg")

REASON: Final = "telegram"
# Одна-две сетевые неудачи опроса подряд — обычный обрыв длинного соединения (NAT, перезапуск аплинка), aiogram сам
# переспрашивает через секунды; три подряд — Telegram с хоста действительно не отвечает
UNREACHABLE_STREAK: Final = 3

_REFUSED: Final = (TelegramUnauthorizedError, TelegramNotFound)      # Telegram ответил и токен не принял
# Telegram не ответил; ответ не JSON — HTML-страница фронта при 5xx (как у `api.ask` на старте)
_SILENT: Final = (TelegramNetworkError, TelegramServerError, ClientDecodeError)


def _polls(method: object) -> bool:
    """Запрос — опрос (`getUpdates`); проверкой без сужения типа: запрос уходит дальше тем же, каким пришёл."""
    return isinstance(method, GetUpdates)


def _unnamed(why: str) -> AdapterInfo:
    return AdapterInfo(provider="telegram", bot_id=None, username="", name="", ok=False,
                       why="refused" if why == "refused" else "unreachable")


def _named(me: BotFullInfo) -> AdapterInfo:
    return AdapterInfo(provider="telegram", bot_id=me.id, username=(me.username or "")[:64],
                       name=(me.first_name or "")[:128], ok=True)


def _word(info: AdapterInfo) -> str:
    return "ok" if info.ok else (info.why or "unreachable")


class Alive(BaseRequestMiddleware):
    """Посредник запросов сессии бота: первый удачный ответ на `getUpdates` — отметка жизни агенту; смены связи с
    Telegram — порту интерфейса (`port.named`)."""

    def __init__(self, link: Link, port: UiPort) -> None:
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
        """Вопрос «кто бот» после возврата связи в пути (`api.ask`: ответ `getMe`, который aiogram помнит в боте)."""
        return self._asking is not None

    async def __call__(self, make_request: NextRequestMiddlewareType[TelegramType], bot: Bot,
                       method: TelegramMethod[TelegramType]) -> Response[TelegramType]:
        polls = _polls(method)
        try:
            result = await make_request(bot, method)
        except _REFUSED:
            self._fails = 0
            self._tell(_unnamed("refused"))
            raise
        except _SILENT:
            # сетевой сбой иного запроса — не опрос: «не отвечает» судит только длинный опрос
            if polls:
                self._fails += 1
                if self._fails >= UNREACHABLE_STREAK:
                    self._tell(_unnamed("unreachable"))
            raise
        except TelegramAPIError:
            self._fails = 0                                      # Telegram ответил: слово то же
            raise
        self._fails = 0
        if isinstance(method, GetMe) and isinstance(result, BotFullInfo):
            self._tell(_named(result))
            return result
        if not polls:
            return result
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
