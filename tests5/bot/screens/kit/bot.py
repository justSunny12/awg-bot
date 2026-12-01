"""Бот стенда экранов: настоящее соединение с агентом по сокету, вход, диспетчер роли и бот aiogram тем же
построителем, что у процесса (HTML, без превью), — над подставным Telegram с памятью чатов (`tests5.bot._chat`).

    bot = await connect(agent.path, tmp_path, clock)
    await bot.say(1001, "/start")
    await bot.press(1001, "m:info")      # нажатие на живое меню чата
    await bot.close()

Имя бота — `test_bot` (по нему стенд судит ссылки `t.me/…?start=`), номер — из токена подставного Telegram.
Часы входа — часы мира стенда: «сейчас» показа то же, что у агента.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.types import Message, Update

from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.settings import api as settings_api
from awgbot.bot import main as process, routers
from awgbot.bot.agent import Link
from awgbot.bot.api import Port
from awgbot.bot.handlers import home
from awgbot.bot.middleware import Gate
from awgbot.bot.store import Db, open_store
from tests5.bot._chat import BOT_ID, TOKEN, Tg
from tests5.kit import FakeClock

from .checks import BOT_USERNAME
from .tape import is_menu

PAUSE = (0.01, 0.05)                 # отступ переподключения бота стенда, с
RIDE = 0.3                           # сколько вызов ждёт поднятия соединения, с


@dataclass
class StandBot:
    tg: Tg
    bot: Bot
    port: Port
    link: Link
    db: Db
    gate: Gate
    dp: Dispatcher
    role: str
    _upd: int = 0

    def _next(self) -> int:
        self._upd += 1
        return self._upd

    async def feed(self, update: Update) -> None:
        await self.dp.feed_update(self.bot, update)

    def message(self, chat: int, text: str) -> Message:
        """Сообщение человека в чат (уже в памяти чата), ещё не поданное боту."""
        return self.tg.says(chat, text)

    async def send(self, msg: Message) -> None:
        body = msg.model_dump(by_alias=True, exclude_none=True)
        await self.feed(Update.model_validate({"update_id": self._next(), "message": body}, context={"bot": self.bot}))

    async def say(self, chat: int, text: str) -> int:
        """Человек пишет боту; номер его сообщения."""
        msg = self.message(chat, text)
        await self.send(msg)
        return msg.message_id

    def live(self, chat: int) -> int:
        """Живое меню чата: последнее сообщение бота с кнопками, кроме единственной «Скрыть»."""
        found = [mid for mid, v in self.tg.chats.get(chat, {}).items() if v["mine"] and is_menu(v["kb"])]
        assert found, f"в чате {chat} нет меню, которое можно нажать"
        return found[-1]

    async def press(self, chat: int, data: str, mid: int | None = None) -> int:
        """Нажатие кнопки `data` под сообщением `mid` (по умолчанию — живое меню); номер сообщения."""
        under = mid if mid is not None else self.live(chat)
        await self.feed(self.tg.update(chat, under, data))
        return under

    async def close(self) -> None:
        try:
            await self.link.close()
        finally:
            await asyncio.to_thread(self.db.close)


async def connect(path: str, folder: Path, clock: FakeClock) -> StandBot:
    """Бот стенда на сокете агента `path`: соединение, пояс показа в хранилище, вход и диспетчер роли привета."""
    tg = Tg()
    bot = process._bot(TOKEN, lambda: tg)
    assert bot is not None, "токен стенда не по форме"
    tg.bot = bot
    port = Port(asyncio.get_running_loop(), sessions=Tg)
    port.named(AdapterInfo(provider="telegram", bot_id=BOT_ID, username=BOT_USERNAME, name="Test", ok=True))
    ui: Any = port                                       # порт исполняется частью, как у процесса (`main.py`)
    link = Link(ui, path=path, pause=PAUSE, ride=RIDE)
    db = open_store(Path(folder) / "ui")
    try:
        role = await link.start()
        await process._zone(link.of(settings_api.Api, "settings"), db)
        gate = Gate(link, ui, db, home.show_main, now=clock.now)
        dp = routers.make_dispatcher(role, link=link, port=ui, db=db, gate=gate)
        # имя бота для ссылок главных — `Port.identity()`; диспетчер процесса порт в данные обновления пока не
        # кладёт (строка `dp["port"]` в `routers.make_dispatcher`) — до неё стенд кладёт его сам
        dp["port"] = ui
    except BaseException:
        await link.close()
        db.close()
        raise
    return StandBot(tg, bot, port, link, db, gate, dp, role)


__all__ = ["PAUSE", "RIDE", "StandBot", "connect"]
