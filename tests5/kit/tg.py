"""Подставная сессия Bot API: каждый метод aiogram — записью по порядку, ответ — по заданной таблице.

    tg = Tg().on("getMe", ok({"id": 4242, "is_bot": True, "first_name": "Alpha", "username": "alpha_bot"}))
    bot = Bot("4242:" + "DUMMY" * 5, session=tg)
    …
    assert tg.names() == ["getMe"]

Запись (`sent`) — сами объекты методов aiogram (`SendMessage`, `EditMessageText`, …): в них метод, чат, номер
сообщения, текст и разметка ровно такими, какими их отдал код бота. Из неё собирают ленту экранов, поэтому она
полная и не правится ни сессией, ни стендом.

Ответы на имя метода Bot API берутся по порядку, последний остаётся на следующие вызовы. Ответ:
- `ok(result)` — успех: результат разбирается aiogram в его тип (`User`, `Message`, `True`);
- `bad(text)` — 400 с этим описанием (`TelegramBadRequest`); `unauthorized()` — 401; `not_found()` — 404;
- `net(connect=True)` — сетевой сбой с причиной соединения (`ClientConnectorError` в `__cause__`, как у
  aiogram), `net(connect=False)` — сбой уже отправленного запроса (срок);
- `hang()` — ответа нет, пока ждущего не отменят.
Ответы ошибкой Bot API проходят разбор ответа самой aiogram (`check_response`): исключение — то, что код бота
получит от настоящего Telegram. Метода без ответа в таблице — `AssertionError`: тест не задал, что ответит
Telegram.
"""
from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any, AsyncGenerator, Awaitable, Callable

import aiohttp
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods.base import TelegramMethod
from aiohttp.client_reqrep import ConnectionKey

if TYPE_CHECKING:
    from aiogram import Bot

Reply = Callable[["Tg", "Bot", TelegramMethod[Any]], Awaitable[Any]]


def _answer(status: int, body: dict[str, Any]) -> Reply:
    async def reply(tg: Tg, bot: Bot, method: TelegramMethod[Any]) -> Any:
        return tg.check_response(bot=bot, method=method, status_code=status, content=json.dumps(body)).result
    return reply


def ok(result: Any) -> Reply:
    return _answer(200, {"ok": True, "result": result})


def bad(text: str) -> Reply:
    return _answer(400, {"ok": False, "error_code": 400, "description": text})


def unauthorized() -> Reply:
    return _answer(401, {"ok": False, "error_code": 401, "description": "Unauthorized"})


def not_found() -> Reply:
    return _answer(404, {"ok": False, "error_code": 404, "description": "Not Found"})


def connect_refused() -> aiohttp.ClientConnectorError:
    """Отказ маршрута при установлении соединения — так aiohttp называет «соединение не установилось»."""
    fields: list[Any] = ["api.telegram.org", 443, True] + [None] * (len(ConnectionKey._fields) - 3)
    return aiohttp.ClientConnectorError(ConnectionKey(*fields), OSError(113, "No route to host"))


def net(*, connect: bool) -> Reply:
    async def reply(tg: Tg, bot: Bot, method: TelegramMethod[Any]) -> Any:
        if connect:
            raise TelegramNetworkError(method=method, message="ClientConnectorError") from connect_refused()
        raise TelegramNetworkError(method=method, message="Request timeout error") from asyncio.TimeoutError()
    return reply


def hang() -> Reply:
    async def reply(tg: Tg, bot: Bot, method: TelegramMethod[Any]) -> Any:
        await asyncio.Event().wait()
    return reply


class Tg(BaseSession):
    """Сессия Bot API без сети: запись методов и ответы по таблице."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[TelegramMethod[Any]] = []
        self.timeouts: list[int | None] = []
        self.closed = 0
        self._table: dict[str, list[Reply]] = {}

    def on(self, method: str, *replies: Reply) -> Tg:
        """Ответы на метод Bot API (`getMe`, `sendMessage`) — по порядку, последний остаётся."""
        self._table.setdefault(method, []).extend(replies)
        return self

    def reset(self, method: str) -> Tg:
        """Забыть ответы метода (запись остаётся)."""
        self._table.pop(method, None)
        return self

    def names(self) -> list[str]:
        return [m.__api_method__ for m in self.sent]

    async def make_request(self, bot: Bot, method: TelegramMethod[Any], timeout: int | None = None) -> Any:
        self.sent.append(method)
        self.timeouts.append(timeout)
        replies = self._table.get(method.__api_method__)
        if not replies:
            raise AssertionError(f"Tg: no reply for {method.__api_method__}")
        reply = replies.pop(0) if len(replies) > 1 else replies[0]
        return await reply(self, bot, method)

    async def stream_content(self, url: str, headers: dict[str, Any] | None = None, timeout: int = 30,
                             chunk_size: int = 65536, raise_for_status: bool = True) -> AsyncGenerator[bytes, None]:
        raise AssertionError("Tg: no file downloads")
        yield b""                                                # noqa: unreachable — генератор по подписи

    async def close(self) -> None:
        self.closed += 1


__all__ = ["Reply", "Tg", "bad", "connect_refused", "hang", "net", "not_found", "ok", "unauthorized"]
