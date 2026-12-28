"""Бот стенда экранов: настоящее соединение с агентом по сокету, вход, диспетчер роли и бот aiogram тем же
построителем, что у процесса (HTML, без превью), — над подставным Telegram с памятью чатов (`tests5.bot._chat`).
Учёт сообщений (`lists.msgs`) висит на сессии бота, как у процесса: без записей отправленного такт после полуночи
и правка ссылок в действии не видят ни одного сообщения.

    bot = await connect(agent.path, tmp_path, clock)
    await bot.say(1001, "/start")
    await bot.press(1001, "m:info")      # нажатие на живое меню чата
    await bot.close()

Имя бота — `test_bot` (по нему стенд судит ссылки `t.me/…?start=`), номер — из токена: у бота сервера — токен
подставного Telegram.
Часы входа — часы мира стенда: «сейчас» показа то же, что у агента.

Доставка событий агента — цикл процесса (`bot/events/loop.Loop`) тем же кодом: `deliver()` гонит его круги, пока
очередь «к отправке» не опустеет или круг ничего не сдвинет (строка ждёт адресата, который этому боту не писал);
ожидания повода нет — круг зовётся, только когда очередь не пуста, а темп Telegram не спит (подставной чат пределов
не держит, порядок отправок — тот же).
"""
from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.types import Message, Update

from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.settings import api as settings_api
from awgbot.bot import main as process, routers, zone
from awgbot.bot.agent import SELF, Link, acting
from awgbot.bot.events import loop as events_loop
from awgbot.bot.api import UiPort
from awgbot.bot.handlers import home
from awgbot.bot.lists import msgs
from awgbot.bot.middleware import Gate
from awgbot.bot.store import Db, open_store
from awgbot.bot.tg.pace import Pace
from tests5.bot._chat import TOKEN, Tg
from tests5.kit import FakeClock

from .checks import BOT_USERNAME
from .tape import is_menu

PAUSE = (0.01, 0.05)                 # отступ переподключения бота стенда, с
RIDE = 0.3                           # сколько вызов ждёт поднятия соединения, с
ROUNDS = 50                          # предел кругов доставки на шаг: больше — очередь не сходится, провал стенда


async def _no_sleep(_s: float) -> None:
    return None


# часы последнего поднятого стенда: «сейчас» показа (`lists.msgs.utc_now`) берёт их же (`conftest.py`)
_clock: list[FakeClock] = []


def now() -> datetime:
    return _clock[-1].now() if _clock else datetime.now(timezone.utc)


class StandTg(Tg):
    """Подставной Telegram стенда: дата сообщения — по часам стенда. Настоящая или постоянная разошлась бы с «сейчас»
    показа, и «Скрыть» на свежем сообщении считалась бы отжившей."""

    def __init__(self, clock: FakeClock) -> None:
        self._stand = clock
        super().__init__()

    @property
    def date(self) -> datetime:                               # type: ignore[override]
        return self._stand.now()

    @date.setter
    def date(self, _: datetime) -> None:
        return None


@dataclass
class StandBot:
    tg: Tg
    bot: Bot
    port: UiPort
    link: Link
    db: Db
    gate: Gate
    dp: Dispatcher
    role: str
    queue: events_loop.Loop
    side: set[asyncio.Task[Any]] = field(default_factory=set)
    _upd: int = 0
    token: str = TOKEN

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

    def sign(self, chat: int, name: str, handle: str = "") -> None:
        """Подпись аккаунта человека чата `chat` — с ней приходят его сообщения и нажатия."""
        self.tg.sign(chat, name, handle)

    def menu(self, chat: int) -> int | None:
        """Живое меню чата: последнее сообщение бота с кнопками, кроме единственной «Скрыть»; меню нет — `None`."""
        found = [mid for mid, v in self.tg.chats.get(chat, {}).items() if v["mine"] and is_menu(v["kb"], v["text"])]
        return found[-1] if found else None

    def live(self, chat: int) -> int:
        """Живое меню чата; оно обязано быть."""
        found = self.menu(chat)
        assert found is not None, f"в чате {chat} нет меню, которое можно нажать"
        return found

    async def press(self, chat: int, data: str, mid: int | None = None) -> int:
        """Нажатие кнопки `data` под сообщением `mid` (по умолчанию — живое меню); номер сообщения."""
        under = mid if mid is not None else self.live(chat)
        body = self.tg.update(chat, under, data).model_dump(by_alias=True, exclude_none=True)
        # у Telegram каждое нажатие — свой запрос; подставной чат называет запрос по сообщению, и второе нажатие
        # под тем же меню ушло бы в ленту «повторным ответом»
        body["callback_query"]["id"] = f"q{under}-{body['update_id']}"
        await self.feed(Update.model_validate(body, context={"bot": self.bot}))
        return under

    async def deliver(self) -> int:
        """Круги цикла доставки, пока очередь «к отправке» не пуста и круг её сдвигает; ответ — сколько кругов."""
        waiting = self.link.of(eventq_api.Api, "notify.eventq").waiting
        for n in range(ROUNDS):
            with acting(SELF):
                rows = await waiting(events_loop.CHANNEL)
            if not rows:
                return n
            # круг процесса: 0 — сдвинул; пауза или отступ — дальше без сна не сдвинется
            if await self.queue.once() != 0.0:
                return n + 1
        raise AssertionError(f"очередь событий не опустела за {ROUNDS} кругов")

    async def close(self) -> None:
        for task in list(self.side):
            task.cancel()
        await asyncio.gather(*self.side, return_exceptions=True)
        try:
            await self.link.close()
        finally:
            await asyncio.to_thread(self.db.close)


async def connect(path: str, folder: Path, clock: FakeClock, *, token: str = TOKEN) -> StandBot:
    """Бот стенда на сокете агента `path`: соединение, пояс показа в хранилище, вход и диспетчер роли привета.
    `token` — токен бота (номер бота — из него)."""
    _clock[:] = [clock]
    tg = StandTg(clock)
    bot = process._bot(token, lambda: tg)
    assert bot is not None, "токен стенда не по форме"
    tg.bot = bot
    db = open_store(Path(folder) / "ui")
    port = UiPort(asyncio.get_running_loop(), db=db, bot=bot.id, sessions=Tg)
    port.named(AdapterInfo(provider="telegram", bot_id=bot.id, username=BOT_USERNAME, name="Test", ok=True))
    ui: Any = port                                       # порт исполняется частью, как у процесса (`main.py`)
    link = Link(ui, path=path, pause=PAUSE, ride=RIDE)
    try:
        role = await link.start()
        await zone.pull(link.of(settings_api.Api, "settings"), db)
        gate = Gate(link, ui, db, home.show_main, now=clock.now)
        dp = routers.make_dispatcher(role, link=link, port=ui, db=db, gate=gate)
        side: set[asyncio.Task[Any]] = set()

        def aside(job: Coroutine[Any, Any, None]) -> None:
            # фоновый повтор правки после 429 — задача стенда, снимается на закрытии, как у процесса
            task = asyncio.ensure_future(job)
            side.add(task)
            task.add_done_callback(side.discard)

        # учёт сообщений — до первого сообщения, как у процесса; часы записей — часы мира
        msgs.attach(bot, db, spawn=aside, now=clock.now)
        async def relook() -> None:
            if await process._gateways(link, db):
                gate.forget(None)

        queue = events_loop.Loop(link, bot, db, pace=Pace(sleep=_no_sleep), forget=gate.forget,
                                 rezone=lambda: zone.renew(link.of(settings_api.Api, "settings"), db, gate.forget,
                                                           strict=True),
                                 relook=relook, username=lambda: BOT_USERNAME, now=clock.now, sleep=_no_sleep)
    except BaseException:
        await link.close()
        db.close()
        raise
    return StandBot(tg, bot, port, link, db, gate, dp, role, queue, side, token=token)


__all__ = ["PAUSE", "RIDE", "ROUNDS", "StandBot", "TOKEN", "connect"]
