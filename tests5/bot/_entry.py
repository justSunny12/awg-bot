"""Стенд входа бота: подставной агент на настоящем сокете, настоящее соединение бота, подставная сессия Bot API
(`tests5/kit/tg.py`), хранилище на временной базе и настоящий диспетчер aiogram.

    async with entry(sockdir, who=ADMIN) as s:
        await s.feed(s.says(7, "/start"))
        assert s.got[0]["role"] == "admin"

`got` — данные обновления, с которыми позван обработчик-проба (в порядке обновлений); `act` — что проба делает
внутри (вызов агента, исключение). `main` — главная роли: записаны (номер чата, данные). Часы показа и счёт
пауз — переданные (`now`, `t`). Нажатие — под сообщением бота (`live`), без сообщения (`inline`: Telegram прислал
`inline_message_id`) или под недоступным сообщением (`gone`).
"""
from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import os
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable

from aiogram import Bot, Dispatcher, Router
from aiogram.types import CallbackQuery, Message, Update

from awgbot.agent.access import api as access_api
from awgbot.agent.access.model import Who
from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.identity import api as identity_api
from awgbot.bot.agent import Link
from awgbot.bot.api import UiPort
from awgbot.bot.middleware import Gate
from awgbot.bot.place import Place
from awgbot.bot.store import open_store
from tests5.bot._agent import Agent
from tests5.kit.tg import Tg, ok

BOT_ID = 4242
WHEN = dt.datetime(2026, 11, 1, 12, 0, tzinfo=dt.timezone.utc)
RIDE = 0.3


def who(uid: int, *roles: str, participant: bool = True, state: str = "active") -> Who:
    return Who(actor=f"telegram:{uid}", participant=uid if participant else None, roles=list(roles),
               profile=None, holder=None, held=[], name="", state=state)


def admin(uid: int = 7) -> Who:
    return who(uid, "admin")


def stranger(uid: int = 7) -> Who:
    return who(uid, participant=False, state="none")


def person(uid: int, first: str = "Ann", username: str | None = "ann") -> dict[str, Any]:
    out: dict[str, Any] = {"id": uid, "is_bot": False, "first_name": first}
    if username is not None:
        out["username"] = username
    return out


def _bot_message(chat: int, mid: int) -> dict[str, Any]:
    # дата числом, как у Bot API: этот же словарь — ответ подставного Telegram, а он идёт через JSON
    return {"message_id": mid, "date": int(WHEN.timestamp()), "chat": {"id": chat, "type": "private"},
            "from": {"id": BOT_ID, "is_bot": True, "first_name": "Alpha"}, "text": "m",
            "reply_markup": {"inline_keyboard": [[{"text": "a", "callback_data": "a"}]]}}


class Stand:
    def __init__(self, sockdir: str, whom: Who, *, named: int | None, token_id: int,
                 wait: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self.agent = Agent(os.path.join(sockdir, "agent.sock"), caps=("server", "access", "identity"))
        self.access = self.agent.module("access", access_api.Api).answer("whoami", whom)
        self.identity = self.agent.module("identity", identity_api.Api).answer("seen", True) \
            .answer("label_refresh", True)
        self.tg = Tg().on("answerCallbackQuery", ok(True)).on("editMessageReplyMarkup", ok(True)) \
            .on("deleteMessage", ok(True)).on("sendMessage", ok(_bot_message(7, 900))) \
            .on("sendRichMessage", ok(_bot_message(7, 901)))
        self.bot = Bot(f"{token_id}:" + "DUMMY" * 5, session=self.tg)
        self.db = open_store(Path(sockdir) / "ui")
        self.port = UiPort(asyncio.get_running_loop(), db=self.db, bot=token_id, sessions=Tg)
        if named is not None:
            self.port.named(AdapterInfo(provider="telegram", bot_id=named, username="alpha_bot", name="Alpha", ok=True))
        self.link = Link(self.port, path=self.agent.path, pause=(0.01, 0.05), ride=RIDE)
        self.t = 0.0
        self.got: list[dict[str, Any]] = []
        self.act: Callable[[dict[str, Any]], Awaitable[Any]] | None = None
        self.main: list[tuple[Place, dict[str, Any]]] = []
        self.gate = Gate(self.link, self.port, self.db, self._show_main, now=lambda: WHEN, mono=lambda: self.t,
                         wait=wait)
        self.dp = self._dispatcher()
        self._mid = 100
        self._upd = 0

    async def _show_main(self, bot: Bot, place: Place, **ctx: Any) -> None:
        self.main.append((place, ctx))

    def _dispatcher(self) -> Dispatcher:
        probe = Router(name="probe")

        async def run(data: dict[str, Any]) -> None:
            self.got.append(data)
            if self.act is not None:
                await self.act(data)

        @probe.message()
        async def on_message(message: Message, **data: Any) -> None:
            await run(data)

        @probe.callback_query()
        async def on_press(cb: CallbackQuery, **data: Any) -> None:
            await run(data)

        dp = Dispatcher()
        dp["db"] = self.db
        dp.message.outer_middleware(self.gate)
        dp.callback_query.outer_middleware(self.gate)
        dp.include_router(probe)
        return dp

    # ── обновления ──────────────────────────────────────────────────────
    def _next(self) -> int:
        self._upd += 1
        return self._upd

    def says(self, uid: int, text: str | None = "t", *, chat: dict[str, Any] | None = None,
             anonymous: bool = False, extra: dict[str, Any] | None = None) -> Update:
        self._mid += 1
        msg: dict[str, Any] = {"message_id": self._mid, "date": WHEN,
                               "chat": chat if chat is not None else {"id": uid, "type": "private"}}
        if not anonymous:
            msg["from"] = person(uid)
        if text is not None:
            msg["text"] = text
        msg.update(extra or {})
        return Update.model_validate({"update_id": self._next(), "message": msg}, context={"bot": self.bot})

    def presses(self, uid: int, data: str = "x", mid: int = 500, *, form: str = "live") -> Update:
        cb: dict[str, Any] = {"id": f"q{self._next()}", "from": person(uid), "chat_instance": "ci", "data": data}
        if form == "live":
            cb["message"] = _bot_message(uid, mid)
        elif form == "gone":                                     # недоступное сообщение: Bot API шлёт date = 0
            cb["message"] = {"message_id": mid, "date": 0, "chat": {"id": uid, "type": "private"}}
        else:
            assert form == "inline", form
            cb["inline_message_id"] = f"im{mid}"
        return Update.model_validate({"update_id": self._upd, "callback_query": cb}, context={"bot": self.bot})

    async def feed(self, update: Update) -> Any:
        return await self.dp.feed_update(self.bot, update)

    def whoami_calls(self) -> int:
        return len(self.access.calls_of("whoami"))


@contextlib.asynccontextmanager
async def entry(sockdir: str, whom: Who | None = None, *, named: int | None = BOT_ID,
                token_id: int = BOT_ID, wait: Callable[[float], Awaitable[None]] = asyncio.sleep) -> AsyncIterator[Stand]:
    s = Stand(sockdir, whom if whom is not None else admin(), named=named, token_id=token_id, wait=wait)
    await s.agent.start()
    try:
        await s.link.start()
        yield s
    finally:
        await s.link.close()
        await s.agent.stop()
        s.db.close()


def sent_texts(tg: Tg) -> list[str]:
    """Всё, что бот сказал человеку: тексты сообщений и всплывашек."""
    out = []
    for m in tg.sent:
        text = getattr(m, "text", None)
        if isinstance(text, str):
            out.append(text)
    return out


__all__ = ["BOT_ID", "RIDE", "Stand", "WHEN", "admin", "entry", "person", "sent_texts", "stranger", "who"]
