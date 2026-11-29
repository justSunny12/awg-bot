"""session.py — сессия Bot API бота: короткое соединение и повтор.

У aiogram один таймаут на весь запрос — 60 с, и он же ждёт установления TCP-соединения: когда аплинк теряет
часть SYN к Telegram (с сервера и через NAT шлюзов это наблюдалось минутами), каждое зависшее соединение держит
кнопку или уведомление минуту. Здесь установление соединения ограничено `CONNECT_S`, и неудача ИМЕННО соединения
(таймаут connect, отказ маршрута) повторяется до `ATTEMPTS` раз: запрос при этом ещё не ушёл, повтор безопасен
для любого метода. Таймаут уже отправленного запроса и ответы Bot API — без повторов. Причина ошибки соединения
в журнал не пишется (только имя её класса): в ней адрес запроса с токеном (`aiohttp` `ConnectionTimeoutError`).

Сессия всегда прибита к IPv4 (проект только IPv4): v6-адрес API уходит мимо туннеля на шлюзе или в никуда на
сервере. Выключателя нет — случая, где он нужен, у проекта нет.
"""
from __future__ import annotations

import asyncio
import logging
import socket
from typing import TYPE_CHECKING, Any, Final, cast

import aiohttp
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods.base import TelegramMethod, TelegramType

from awgbot.common import timeouts

if TYPE_CHECKING:
    from aiogram import Bot

log = logging.getLogger("awgbot.bot.tg")

CONNECT_S: Final = timeouts.OUT_CONNECT     # на установление TCP-соединения с api.telegram.org
TOTAL_S: Final = timeouts.OUT_TOTAL         # весь запрос: наружу не дольше 10 с (у getUpdates — свой, от опроса)
ATTEMPTS: Final = 3                         # попыток соединения на один запрос
RETRY_PAUSE_S = 0.5                         # пауза между попытками

_CONNECT_ERRORS: Final = (aiohttp.ServerTimeoutError, aiohttp.ClientConnectorError)


class RetryingSession(AiohttpSession):
    """`AiohttpSession` с ограничением на соединение и повтором неудачного connect."""

    def __init__(self, *, connect_s: float = CONNECT_S, attempts: int = ATTEMPTS, **kwargs: Any) -> None:
        kwargs.setdefault("timeout", TOTAL_S)
        super().__init__(**kwargs)
        self.connect_s = float(connect_s)
        self.attempts = max(1, int(attempts))
        # проект только IPv4: v6-адрес API — мимо туннеля (шлюз) или в никуда (сервер), не тратить на него и паузу перебора
        self._connector_init["family"] = socket.AF_INET

    async def make_request(self, bot: Bot, method: TelegramMethod[TelegramType],
                           timeout: int | None = None) -> TelegramType:
        """Тот же запрос aiogram, но с таймаутом соединения и повтором, если соединение не установилось
        (причина — в `__cause__` сетевой ошибки). Явный `timeout` (длинный опрос `getUpdates`) — общий
        предел запроса вместо `TOTAL_S`; соединение и тогда короткое."""
        total = self.timeout if timeout is None else timeout
        tmo = aiohttp.ClientTimeout(total=float(total), sock_connect=self.connect_s)
        for attempt in range(1, self.attempts + 1):
            try:
                return await super().make_request(bot, method, timeout=cast(Any, tmo))
            except TelegramNetworkError as e:
                cause = e.__cause__
                if attempt < self.attempts and isinstance(cause, _CONNECT_ERRORS):
                    log.info("Bot API: соединение не установилось (%s) — попытка %d из %d",
                             type(cause).__name__, attempt, self.attempts)
                    await asyncio.sleep(RETRY_PAUSE_S)
                    continue
                raise
        raise AssertionError("unreachable")


def make() -> RetryingSession:
    return RetryingSession()


__all__ = ["ATTEMPTS", "CONNECT_S", "RETRY_PAUSE_S", "RetryingSession", "TOTAL_S", "make"]
