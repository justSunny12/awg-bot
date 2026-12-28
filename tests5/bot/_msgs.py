"""Обвязка тестов учёта и правки сообщений (`bot/lists/msgs`): настоящий `Bot` на подставном Telegram с памятью
чатов (`_chat.py`) и посредником учёта, как в работе; хранилище бота на временной базе; подставные часы темпа
(сон ставит ждущего в очередь пробуждений, часы двигает `run`, когда работы базы в потоке вернулись); «сейчас»
записей — `rig.now`.
"""
from __future__ import annotations

import asyncio
import heapq
from collections.abc import Awaitable, Callable, Coroutine
from datetime import datetime, timedelta, timezone
from typing import Any, TypeVar

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.bot.keyboards.common import hide_only
from awgbot.bot.lists import msgs
from awgbot.bot.lists.msgs import heal, scan
from awgbot.bot.place import Place
from awgbot.bot.store import Db, meta, open_store, snaps
from awgbot.bot.store import msgs as records
from awgbot.bot.tg import pace as tg_pace
from awgbot.bot.tg import rich
from awgbot.render import links
from awgbot.render.textfmt import rich as blocks
from awgbot.render.textfmt.base import deep_link
from tests5.bot._chat import telegram

CHAT, OTHER = 5550001, 5550002
UTC3 = timezone(timedelta(hours=3))
T0 = datetime(2026, 10, 27, 14, 5, tzinfo=UTC3)
USERNAME = "awgtest_bot"
MENU = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="👥 Пользователи", callback_data="m:users")]])
HIDE = hide_only()
EXTEND = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="⏱ Продлить", callback_data="ext:take:5")], *HIDE.inline_keyboard])
T = TypeVar("T")


class VClock:
    """Подставные часы темпа. Сон ставит ждущего в очередь пробуждений; `run` будит следующего, только когда
    работ базы в потоке нет и за последние такты ни одна не начиналась и не кончалась (`work`): разбуженный
    успевает дойти от старта до своего запроса, сколько бы поток базы ни писал под нагрузкой, — короткой
    настоящей паузы для этого мало. Сами работы остаются в потоке, как в работе."""

    def __init__(self) -> None:
        self.now = 0.0
        self._wake: list[tuple[float, int, asyncio.Future[None]]] = []
        self._n = 0
        self.busy = 0                                            # работ базы в потоке сейчас
        self.moves = 0                                           # начал и концов работ: тишина — без перемен

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._n += 1
        heapq.heappush(self._wake, (self.now + max(0.0, float(seconds)), self._n, fut))
        await fut

    def work(self, real: Callable[..., Awaitable[T]]) -> Callable[..., Awaitable[T]]:
        """Обёртка `Db.run`, которую часы считают: пока работа не вернулась в цикл, время стоит."""
        async def counted(*args: Any, **kw: Any) -> T:
            self.busy += 1
            self.moves += 1
            try:
                return await real(*args, **kw)
            finally:
                self.busy -= 1
                self.moves += 1
        return counted

    async def run(self, aw: Awaitable[Any]) -> Any:
        task = asyncio.ensure_future(aw)
        idle = quiet = 0
        seen = self.moves
        while not task.done():
            await asyncio.sleep(0.002)
            if task.done():
                break
            if self.busy or self.moves != seen:
                seen, quiet = self.moves, 0
                continue
            if not self._wake:
                idle += 1
                assert idle < 2500, "задача стоит, а будить некого"
                continue
            quiet += 1
            if quiet < 3:                                        # дать разбуженным дойти до следующего ожидания
                continue
            idle = quiet = 0
            at, _, fut = heapq.heappop(self._wake)
            self.now = max(self.now, at)
            fut.set_result(None)
        return task.result()


class Rig:
    def __init__(self, tmp_path: Any, monkeypatch: Any) -> None:
        self.db = open_store(tmp_path / "ui")
        self.clk = VClock()
        monkeypatch.setattr(self.db, "run", self.clk.work(self.db.run))
        meta.set_zone(self.db, "UTC+3")
        self.bot, self.tg = telegram()
        self.tg.date = T0
        self.tg.clock = self.clk
        self.pace = tg_pace.Pace(clock=self.clk, sleep=self.clk.sleep)
        monkeypatch.setattr(tg_pace, "of", lambda bot: self.pace)
        monkeypatch.setattr(heal, "_locks", {})
        monkeypatch.setattr(heal, "_retry", {})
        self.now = T0
        self.tasks: set[asyncio.Task[None]] = set()
        msgs.attach(self.bot, self.db, spawn=self.spawn, now=lambda: self.now)

    def spawn(self, job: Coroutine[Any, Any, None]) -> None:
        task = asyncio.ensure_future(job)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def run(self, aw: Awaitable[Any]) -> Any:
        return await self.clk.run(aw)

    async def settle(self) -> None:
        """Дождаться фоновых повторов по подставным часам."""
        if self.tasks:
            await self.clk.run(asyncio.gather(*list(self.tasks)))

    # ── снимки и тексты ──
    def snap(self, chat: int = CHAT) -> str:
        return snaps.keep(self.db, chat, "⚠️ Не добавлено", [f"r{i}.example" for i in range(8)], "", None, 0,
                          lambda left, cut: "", now=self.now, tz=UTC3)

    def fill(self, n: int, chat: int = CHAT) -> None:
        for _ in range(n):
            self.snap(chat)

    def live(self, chat: int = CHAT) -> int:
        with self.db.read() as cur:
            return int(cur.execute("SELECT count(*) FROM ui_snap WHERE chat_id = ? AND gone = ''",
                                   (chat,)).fetchone()[0])

    def row(self, key: str) -> tuple[int, str] | None:
        """(сообщение, причина отметки) снимка; None — снимка и отметки нет."""
        with self.db.read() as cur:
            r = cur.execute("SELECT message_id, gone FROM ui_snap WHERE key = ?", (key,)).fetchone()
        return None if r is None else (int(r[0]), str(r[1]))

    @staticmethod
    def link(key: str, label: str = "и ещё 5", new: bool = False) -> str:
        return deep_link(USERNAME, links.build(scan.SNAP, key=key, new=new), label)

    @staticmethod
    def door(key: str, label: str = "a", new: bool = False) -> str:
        """Та же ссылка в богатом сообщении."""
        return blocks.go(links.build(scan.SNAP, key=key, new=new), label)

    def rec(self, mid: int, chat: int = CHAT) -> records.Msg | None:
        return records.get(self.db, chat, mid)

    def text(self, mid: int, chat: int = CHAT) -> str:
        return str(self.tg.chats[chat][mid]["text"])

    def kb(self, mid: int, chat: int = CHAT) -> Any:
        return self.tg.chats[chat][mid]["kb"]

    def edits(self, mid: int | None = None) -> list[tuple[str, int]]:
        return [(n, m.message_id) for n, m in self.tg.calls
                if n.startswith("editMessage") and (mid is None or m.message_id == mid)]

    async def send(self, text: str, markup: InlineKeyboardMarkup | None = HIDE, chat: int = CHAT) -> int:
        return int((await self.run(self.bot.send_message(chat, text, reply_markup=markup))).message_id)

    async def send_rich(self, html: str, markup: InlineKeyboardMarkup | None = HIDE, chat: int = CHAT) -> int:
        return int((await self.run(rich.send(self.bot, Place(chat), html, markup))).message_id)

    async def evict_first(self) -> int:
        """Дополнить чат до 50 живых снимков и показать 51-й новым сообщением: самый ранний вытеснен."""
        self.fill(50 - self.live())
        return await self.send("Новый итог " + self.link(self.snap()))

    def close(self) -> None:
        self.db.close()


def recorded(db: Db) -> list[str]:
    """HTML каждой записи учёта, какого бы чата она ни была: пусто — записей нет."""
    with db.read() as cur:
        return [str(r[0]) for r in cur.execute("SELECT html FROM ui_msg ORDER BY chat_id, message_id")]


def kb_json(markup: InlineKeyboardMarkup) -> str:
    return markup.model_dump_json(exclude_none=True)
