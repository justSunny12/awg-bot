"""Подставной Telegram для тестов показа: чаты с сообщениями (текст, кнопки) и ответы по правилам Bot API.

Настоящий `aiogram.Bot` поверх подставной сессии: помощники показа зовут те же методы, что в работе.
Правка того же текста и тех же кнопок — отказ «not modified», правка и удаление несуществующего —
отказ «not found», пачка удаления пропускает несуществующие. Отказ по заказу — `fail[метод]`
(очередь: строка — `TelegramBadRequest` с этим описанием, исключение — как есть).
"""
from __future__ import annotations

import datetime as dt
from collections.abc import AsyncGenerator
from typing import Any

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, Update

BOT_ID = 42
TOKEN = f"{BOT_ID}:DUMMY"
WHEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
NOT_MODIFIED = "Bad Request: message is not modified: specified new message content and reply markup are exactly the same"
NOT_FOUND_EDIT = "Bad Request: message to edit not found"
NOT_FOUND_DELETE = "Bad Request: message to delete not found"


def _kb(markup: Any) -> InlineKeyboardMarkup | None:
    if isinstance(markup, InlineKeyboardMarkup) and markup.inline_keyboard:
        return markup
    return None


class Tg(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.chats: dict[int, dict[int, dict[str, Any]]] = {}
        self.calls: list[tuple[str, Any]] = []
        self.toasts: list[str | None] = []
        self.fail: dict[str, list[str | Exception]] = {}
        self.bot: Bot | None = None
        self._mid = 100
        self._upd = 0

    # ── чат ─────────────────────────────────────────────────────────────
    def post(self, chat: int, text: str = "x", markup: InlineKeyboardMarkup | None = None, *,
             mine: bool = True) -> int:
        self._mid += 1
        self.chats.setdefault(chat, {})[self._mid] = {"text": text, "kb": _kb(markup), "mine": mine}
        return self._mid

    def alive(self, chat: int) -> list[int]:
        """Сообщения чата с кнопками — то, что человек ещё может нажать."""
        return [m for m, v in self.chats.get(chat, {}).items() if v["kb"] is not None]

    def has(self, chat: int, mid: int) -> bool:
        return mid in self.chats.get(chat, {})

    def names(self) -> list[str]:
        return [n for n, _ in self.calls]

    def _msg(self, chat: int, mid: int) -> Message:
        v = self.chats[chat][mid]
        sender = {"id": BOT_ID, "is_bot": True, "first_name": "B"} if v["mine"] \
            else {"id": chat, "is_bot": False, "first_name": "P"}
        return Message.model_validate({"message_id": mid, "date": WHEN, "chat": {"id": chat, "type": "private"},
                                       "from": sender, "text": v["text"], "reply_markup": v["kb"]},
                                      context={"bot": self.bot})

    def says(self, chat: int, text: str = "t") -> Message:
        """Сообщение человека в чат."""
        return self._msg(chat, self.post(chat, text, mine=False))

    def _cb(self, chat: int, mid: int, data: str) -> dict[str, Any]:
        msg = self._msg(chat, mid).model_dump(by_alias=True, exclude_none=True)
        return {"id": f"q{mid}", "from": {"id": chat, "is_bot": False, "first_name": "P"},
                "chat_instance": "ci", "message": msg, "data": data}

    def press(self, chat: int, mid: int, data: str = "x") -> CallbackQuery:
        """Нажатие кнопки под сообщением mid."""
        return CallbackQuery.model_validate(self._cb(chat, mid, data), context={"bot": self.bot})

    def update(self, chat: int, mid: int, data: str) -> Update:
        self._upd += 1
        return Update.model_validate({"update_id": self._upd, "callback_query": self._cb(chat, mid, data)},
                                     context={"bot": self.bot})

    # ── Bot API ─────────────────────────────────────────────────────────
    async def make_request(self, bot: Bot, method: Any, timeout: int | None = None) -> Any:
        name = method.__api_method__
        self.calls.append((name, method))
        queue = self.fail.get(name)
        if queue:
            err = queue.pop(0)
            raise TelegramBadRequest(method, err) if isinstance(err, str) else err
        return getattr(self, "_" + name)(method)

    def _sendMessage(self, m: Any) -> Message:
        return self._msg(m.chat_id, self.post(m.chat_id, m.text, m.reply_markup))

    def _editMessageText(self, m: Any) -> Message:
        v = self._find(m, NOT_FOUND_EDIT)
        if v["text"] == m.text and v["kb"] == _kb(m.reply_markup):
            raise TelegramBadRequest(m, NOT_MODIFIED)
        v.update(text=m.text, kb=_kb(m.reply_markup))
        return self._msg(m.chat_id, m.message_id)

    def _editMessageReplyMarkup(self, m: Any) -> Message:
        v = self._find(m, NOT_FOUND_EDIT)
        if v["kb"] == _kb(m.reply_markup):
            raise TelegramBadRequest(m, NOT_MODIFIED)
        v["kb"] = _kb(m.reply_markup)
        return self._msg(m.chat_id, m.message_id)

    def _deleteMessage(self, m: Any) -> bool:
        self._find(m, NOT_FOUND_DELETE)
        del self.chats[m.chat_id][m.message_id]
        return True

    def _deleteMessages(self, m: Any) -> bool:
        for mid in m.message_ids:
            self.chats.get(m.chat_id, {}).pop(mid, None)
        return True

    def _answerCallbackQuery(self, m: Any) -> bool:
        self.toasts.append(m.text)
        return True

    def _find(self, m: Any, why: str) -> dict[str, Any]:
        v = self.chats.get(m.chat_id, {}).get(m.message_id)
        if v is None:
            raise TelegramBadRequest(m, why)
        return v

    async def stream_content(self, url: str, headers: dict[str, Any] | None = None, timeout: int = 30,
                             chunk_size: int = 65536, raise_for_status: bool = True) -> AsyncGenerator[bytes, None]:
        raise NotImplementedError
        yield b""

    async def close(self) -> None:
        return None


def telegram() -> tuple[Bot, Tg]:
    tg = Tg()
    bot = Bot(TOKEN, session=tg)
    tg.bot = bot
    return bot, tg
