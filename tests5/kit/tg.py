"""Подставная сессия Bot API: каждый метод aiogram — записью по порядку, ответ — по заданной таблице.

    tg = Tg().on("getMe", ok(ME))
    bot = Bot("4242:" + "DUMMY" * 5, session=tg)
    …
    assert tg.names() == ["getMe"]

Запись (`sent`) — сами объекты методов aiogram (`SendMessage`, `EditMessageText`, …): в них метод, чат, номер
сообщения, текст и разметка ровно такими, какими их отдал код бота. Из неё собирают ленту экранов, поэтому она
полная и не правится ни сессией, ни стендом.

Ответы на имя метода Bot API берутся по порядку, последний остаётся на следующие вызовы. Ответ:
- `ok(result)` — успех: результат разбирается aiogram в его тип (`BotFullInfo`, `Message`, `True`); `ME` —
  ответ `getMe` бота «Alpha» со всеми обязательными полями `BotFullInfo`;
- `bad(text)` — 400 с этим описанием (`TelegramBadRequest`; «message is not modified», «can't parse entities»
  и прочие отказы — описанием); `unauthorized()` — 401; `not_found()` — 404; `forbidden(text)` — 403
  (`TelegramForbiddenError`: бот заблокирован); `too_large()` — 413 (`TelegramEntityTooLarge`); `server_error()`
  — 500 (`TelegramServerError`); `retry(seconds)` — 429 с `retry_after` (`TelegramRetryAfter`);
- `net(connect=True)` — сетевой сбой с причиной соединения (`ClientConnectorError` в `original`, без цепочки —
  как у aiogram), `net(connect=False)` — сбой уже отправленного запроса (срок);
- `hang()` — ответа нет, пока ждущего не отменят;
- `raw(status, text)` — ответ с этим кодом и телом как есть: не-JSON (страница 502 фронта) aiogram не разбирает
  (`ClientDecodeError` «Failed to decode object»), JSON мимо модели — тоже (`ClientDecodeError` «Failed to
  deserialize object»), JSON ошибки Bot API — исключение по коду; `migrate(chat)` — 400 с `migrate_to_chat_id`
  (`TelegramMigrateToChat`); `conflict()` — 409 (`TelegramConflictError`);
- `raises(error)` — вызов поднимает это исключение как есть (не из разбора ответа: голый срок, сбой сокета).
Файлы для скачивания (`bot.download`) — `file(file_path, содержимое)` рядом с ответом `getFile`; отказ скачивания —
`file(file_path, raises(…))`; скачанное с его сроком — `downloads`.
Ответы ошибкой Bot API проходят разбор ответа самой aiogram (`check_response`): исключение — то, что код бота
получит от настоящего Telegram. Метода без ответа в таблице — `AssertionError`: тест не задал, что ответит
Telegram.
"""
from __future__ import annotations

import asyncio
import json
import re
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


# ответ getMe: в Bot API 10.5 все признаки `BotFullInfo` обязательны — без любого из них aiogram ответ не разберёт
ME: dict[str, Any] = {
    "id": 4242, "is_bot": True, "first_name": "Alpha", "username": "alpha_bot",
    "can_join_groups": False, "can_read_all_group_messages": False, "supports_guest_queries": False,
    "supports_inline_queries": False, "needs_inline_query_location": False, "can_connect_to_business": False,
    "has_main_web_app": False, "has_topics_enabled": False, "allows_users_to_create_topics": False,
    "has_topic_sidebar": False, "can_manage_bots": False, "supports_join_request_queries": False,
}


def ok(result: Any) -> Reply:
    return _answer(200, {"ok": True, "result": result})


def bad(text: str) -> Reply:
    return _answer(400, {"ok": False, "error_code": 400, "description": text})


def unauthorized() -> Reply:
    return _answer(401, {"ok": False, "error_code": 401, "description": "Unauthorized"})


def not_found() -> Reply:
    return _answer(404, {"ok": False, "error_code": 404, "description": "Not Found"})


def forbidden(text: str = "Forbidden: bot was blocked by the user") -> Reply:
    return _answer(403, {"ok": False, "error_code": 403, "description": text})


def too_large() -> Reply:
    return _answer(413, {"ok": False, "error_code": 413, "description": "Request Entity Too Large"})


def server_error() -> Reply:
    return _answer(500, {"ok": False, "error_code": 500, "description": "Internal Server Error"})


def retry(seconds: int) -> Reply:
    return _answer(429, {"ok": False, "error_code": 429, "description": f"Too Many Requests: retry after {seconds}",
                         "parameters": {"retry_after": seconds}})


def raw(status: int, text: str) -> Reply:
    async def reply(tg: Tg, bot: Bot, method: TelegramMethod[Any]) -> Any:
        return tg.check_response(bot=bot, method=method, status_code=status, content=text).result
    return reply


def migrate(chat: int) -> Reply:
    return _answer(400, {"ok": False, "error_code": 400, "description": "Bad Request: group chat was upgraded to a "
                         "supergroup chat", "parameters": {"migrate_to_chat_id": chat}})


def conflict() -> Reply:
    return _answer(409, {"ok": False, "error_code": 409, "description": "Conflict: terminated by other getUpdates "
                         "request; make sure that only one bot instance is running"})


def raises(error: BaseException) -> Reply:
    async def reply(tg: Tg, bot: Bot, method: TelegramMethod[Any]) -> Any:
        raise error
    return reply


def connect_refused() -> aiohttp.ClientConnectorError:
    """Отказ маршрута при установлении соединения — так aiohttp называет «соединение не установилось»."""
    fields: list[Any] = ["api.telegram.org", 443, True] + [None] * (len(ConnectionKey._fields) - 3)
    return aiohttp.ClientConnectorError(ConnectionKey(*fields), OSError(113, "No route to host"))


def net(*, connect: bool) -> Reply:
    async def reply(tg: Tg, bot: Bot, method: TelegramMethod[Any]) -> Any:
        # как aiogram: исходная ошибка aiohttp — в `original`, цепочки нет (в ней адрес с токеном)
        if connect:
            err = TelegramNetworkError(method=method, message="ClientConnectorError")
            err.original = connect_refused()
            raise err from None
        err = TelegramNetworkError(method=method, message="Request timeout error")
        err.original = asyncio.TimeoutError()
        raise err from None
    return reply


def hang() -> Reply:
    async def reply(tg: Tg, bot: Bot, method: TelegramMethod[Any]) -> Any:
        await asyncio.Event().wait()
    return reply


_BOX = re.compile(r"<details[^>]*><summary>.*?</summary>(.*?)</details>", re.S)


def telegram_takes(method: TelegramMethod[Any]) -> None:
    """Богатое сообщение, которое настоящий Telegram отвергнет целиком («RICH_MESSAGE_CONTENT_REQUIRED»), — провал теста:
    раскрываемый блок, где нет ни текста, ни кнопок (пустые абзац и таблица не в счёт; сверено с Bot API 10.5)."""
    html = getattr(getattr(method, "rich_message", None), "html", None) or ""
    for body in _BOX.findall(html):
        assert re.sub(r"<[^>]*>", "", body).strip(), f"Telegram отвергнет: пустой раскрываемый блок в {html[:400]!r}"


class Tg(BaseSession):
    """Сессия Bot API без сети: запись методов и ответы по таблице."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[TelegramMethod[Any]] = []
        self.timeouts: list[int | None] = []
        self.closed = 0
        self._table: dict[str, list[Reply]] = {}
        self.files: dict[str, bytes | Reply] = {}
        self.downloads: list[tuple[str, int]] = []               # скачанное: (file_path, срок запроса, с)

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
        telegram_takes(method)
        self.sent.append(method)
        self.timeouts.append(timeout)
        replies = self._table.get(method.__api_method__)
        if not replies:
            raise AssertionError(f"Tg: no reply for {method.__api_method__}")
        reply = replies.pop(0) if len(replies) > 1 else replies[0]
        return await reply(self, bot, method)

    def file(self, path: str, content: bytes | Reply) -> Tg:
        """Файл Telegram по его `file_path` (ответ `getFile`) для скачивания: содержимое или отказ (`net`, `raises`)."""
        self.files[path] = content
        return self

    async def stream_content(self, url: str, headers: dict[str, Any] | None = None, timeout: int = 30,
                             chunk_size: int = 65536, raise_for_status: bool = True) -> AsyncGenerator[bytes, None]:
        path = next((p for p in self.files if url.endswith("/" + p)), None)
        if path is None:
            raise AssertionError(f"Tg: no file for {url.rsplit('/', 1)[-1]}")
        self.downloads.append((path, timeout))
        got = self.files[path]
        if not isinstance(got, bytes):
            await got(self, None, None)                          # type: ignore[arg-type] — отказ без метода Bot API
            return
        for i in range(0, len(got), chunk_size):
            yield got[i:i + chunk_size]

    async def close(self) -> None:
        self.closed += 1


__all__ = ["ME", "Reply", "Tg", "bad", "conflict", "connect_refused", "forbidden", "hang", "migrate", "net",
           "not_found", "ok", "raises", "raw", "retry", "server_error", "too_large", "unauthorized"]
