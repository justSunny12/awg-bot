"""session.py — сессия Bot API бота: короткое соединение и повтор.

У aiogram один таймаут на весь запрос — 60 с, и он же ждёт установления TCP-соединения: когда аплинк теряет
часть SYN к Telegram (с сервера и через NAT шлюзов это наблюдалось минутами), каждое зависшее соединение держит
кнопку или уведомление минуту. Здесь установление соединения ограничено `CONNECT_S`, и неудача ИМЕННО соединения
(таймаут connect, отказ маршрута) повторяется до `ATTEMPTS` раз: запрос при этом ещё не ушёл, повтор безопасен
для любого метода. Таймаут уже отправленного запроса и ответы Bot API — без повторов. Причина ошибки соединения
в журнал не пишется (только имя её класса): в ней адрес запроса с токеном (`aiohttp` `ConnectionTimeoutError`).

Предел соединения ставит коннектор сессии (`_ShortConnect`), а не таймаут запроса: aiogram сам собирает
`ClientTimeout(total=…)` на каждый запрос, и запросный таймаут в aiohttp целиком заменяет сессионный — предел
соединения, переданный иначе, терялся бы. Причина сетевой ошибки — в `original`: aiogram поднимает
`TelegramNetworkError` без цепочки (`from None`), чтобы адрес с токеном не попал в трассировку; `original` —
неочищенная ошибка aiohttp, поэтому в журнал от неё идёт только имя класса.

Первый посредник сессии — один ответ на нажатие (`answers.Guard`).

Сессия всегда прибита к IPv4 (проект только IPv4): v6-адрес API уходит мимо туннеля на шлюзе или в никуда на
сервере. Выключателя нет — случая, где он нужен, у проекта нет.
"""
from __future__ import annotations

import asyncio
import logging
import socket
from typing import TYPE_CHECKING, Any, Final

import aiohttp
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods.base import TelegramMethod, TelegramType

from awgbot.bot.tg import answers
from awgbot.common import timeouts

if TYPE_CHECKING:
    from aiogram import Bot
    from aiohttp.connector import Connection
    from aiohttp.tracing import Trace

log = logging.getLogger("awgbot.bot.tg")

CONNECT_S: Final = timeouts.OUT_CONNECT     # на установление TCP-соединения с api.telegram.org
TOTAL_S: Final = timeouts.OUT_TOTAL         # весь запрос: наружу не дольше 10 с (у getUpdates — свой, от опроса)
ATTEMPTS: Final = 3                         # попыток соединения на один запрос
RETRY_PAUSE_S = 0.5                         # пауза между попытками

# не `ServerTimeoutError`: это общий предок, и его подкласс `SocketTimeoutError` — таймаут чтения уже отправленного
# запроса (повтор `sendMessage` — сообщение дважды); сертификатные `ClientSSLError` — подкласс ClientConnectorError
_CONNECT_ERRORS: Final = (aiohttp.ConnectionTimeoutError, aiohttp.ClientConnectorError)


class _ShortConnect(aiohttp.TCPConnector):
    """Коннектор с пределом установления соединения `connect_s` поверх таймаута любого запроса."""

    def __init__(self, *, connect_s: float = CONNECT_S, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.connect_s = float(connect_s)

    async def connect(self, req: aiohttp.ClientRequest, traces: list[Trace],
                      timeout: aiohttp.ClientTimeout) -> Connection:
        # общий предел запроса (TOTAL_S или срок длинного опроса) остаётся как есть, короче — только connect
        short = aiohttp.ClientTimeout(total=timeout.total, connect=timeout.connect, sock_read=timeout.sock_read,
                                      sock_connect=self.connect_s, ceil_threshold=timeout.ceil_threshold)
        return await super().connect(req, traces, short)


class RetryingSession(AiohttpSession):
    """`AiohttpSession` с ограничением на соединение и повтором неудачного connect."""

    def __init__(self, *, connect_s: float = CONNECT_S, attempts: int = ATTEMPTS, **kwargs: Any) -> None:
        kwargs.setdefault("timeout", TOTAL_S)
        super().__init__(**kwargs)
        self.connect_s = float(connect_s)
        self.attempts = max(1, int(attempts))
        self._connector_type = _ShortConnect
        self._connector_init["connect_s"] = self.connect_s
        # проект только IPv4: v6-адрес API — мимо туннеля (шлюз) или в никуда (сервер), не тратить на него и паузу перебора
        self._connector_init["family"] = socket.AF_INET
        # первым посредником: второй ответ на нажатие не доходит ни до кого (`answers`)
        answers.guard(self)

    async def make_request(self, bot: Bot, method: TelegramMethod[TelegramType],
                           timeout: int | None = None) -> TelegramType:
        """Тот же запрос aiogram, но с повтором, если соединение не установилось (причина — в `original`
        сетевой ошибки: aiogram поднимает её без цепочки). Явный `timeout` (длинный опрос `getUpdates`) —
        общий предел запроса вместо `TOTAL_S`; соединение и тогда короткое — его предел держит коннектор."""
        for attempt in range(1, self.attempts + 1):
            try:
                return await super().make_request(bot, method, timeout=timeout)
            except TelegramNetworkError as e:
                cause = getattr(e, "original", None)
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
