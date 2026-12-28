"""Обвязка тестов цикла очереди событий: подставная очередь агента с повторной выдачей (строка отдаётся снова,
пока исход не назван), подставные `identity` и `backups` на настоящем сокете, подставной Telegram, темп с
подставными часами — паузы цикла двигают часы сразу.

    async with Rig(sockdir, tmp_path) as r:
        r.queue.put(line(1))
        r.start()
        await until(lambda: r.queue.acks)
"""
from __future__ import annotations

import asyncio
import itertools
import os
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

from aiogram import Bot

from awgbot.agent.backups import api as backups_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Binding, Participant
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.notify.eventq.model import Batch, Digest, Event, Signal
from awgbot.bot.agent import Link
from awgbot.bot.api import UiPort
from awgbot.bot.events.loop import Loop
from awgbot.bot.store import open_store
from awgbot.bot.store import sent as journal
from awgbot.bot.tg.pace import Backoff, Pace
from awgbot.proto.errors import ApiError
from tests5.bot._agent import LIMIT_S, Agent
from tests5.bot._live import INFO, TOKEN, Clock
from tests5.bot.events._kit import AT, event
from tests5.kit.tg import Reply, Tg, ok

OWN = "telegram:4242"                    # отметка привязок, писавших своему боту


class Queue:
    """Очередь подписчика `telegram`: `put` — строки, `signal` — сигналы; `acks` — исходы по порядку, `waits` —
    номер сигнала каждого `wait`. `zero` — строки, чьё `delivered` агент не принимает (ответ 0); `refuse_ack` —
    столько следующих `ack` отказывают, `refuse_rows` — первый `ack` этих строк; `block` — `wait` ждёт этого события."""

    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.rows: dict[int, Event] = {}
        self.digests: list[Digest] = []
        self.signals: list[Signal] = []
        self.acks: list[tuple[tuple[int, ...], str]] = []
        self.waits: list[int] = []
        self.waitings = 0
        self.zero: set[int] = set()
        self.gone: set[int] = set()
        self.refuse_ack = 0
        self.refuse_rows: set[int] = set()
        self.block: threading.Event | None = None
        self.hold_waiting: threading.Event | None = None
        self.idle_s = 0.05

    def put(self, *events: Event) -> None:
        with self.cond:
            for e in events:
                self.rows[e.seq] = e
            self.cond.notify_all()

    def digest(self, d: Digest, *rows: Event) -> None:
        """Сводка; `rows` — её строки: их отдаёт `waiting`, а `wait` — только в сводке."""
        with self.cond:
            self.digests.append(d)
            for e in rows:
                self.rows[e.seq] = e
            self.cond.notify_all()

    def signal(self, n: int, name: str, fields: str = "{}") -> None:
        with self.cond:
            self.signals.append(Signal(n=n, name=name, fields=fields))
            self.cond.notify_all()

    def _batch(self, signal: int) -> Batch:
        grouped = {s for d in self.digests for s in d.seqs}
        return Batch(events=tuple(self.rows[s] for s in sorted(self.rows) if s not in grouped),
                     digests=tuple(self.digests), signals=tuple(s for s in self.signals if s.n > signal))

    def wait(self, channel: str, timeout_s: int = 25, signal: int = 0) -> Batch:
        with self.cond:
            self.waits.append(signal)
        if self.block is not None:
            self.block.wait(LIMIT_S)
        with self.cond:
            got = self._batch(signal)
            if not (got.events or got.digests or got.signals):
                self.cond.wait(min(timeout_s, self.idle_s))
                got = self._batch(signal)
            return got

    def waiting(self, channel: str) -> list[Event]:
        with self.cond:
            self.waitings += 1
        if self.hold_waiting is not None:
            self.hold_waiting.wait(LIMIT_S)
        with self.cond:
            return [self.rows[s] for s in sorted(self.rows)]

    def ack(self, channel: str, seqs: list[int], outcome: str = "delivered") -> int:
        with self.cond:
            self.acks.append((tuple(seqs), outcome))
            if self.refuse_ack:
                self.refuse_ack -= 1
                raise ApiError("unavailable", {"why": "busy"})
            if self.refuse_rows.intersection(seqs):
                self.refuse_rows.difference_update(seqs)
                raise ApiError("unavailable", {"why": "busy"})
            took = 0
            for s in seqs:
                held = s in self.rows or any(s in d.seqs for d in self.digests)
                if s in self.gone:
                    self.rows.pop(s, None)                  # строка уже не ждала: ответ 0, её больше не отдают
                    continue
                if not held or (outcome == "delivered" and s in self.zero):
                    continue
                took += 1
                if outcome != "failed_network":
                    self.rows.pop(s, None)
            if outcome != "failed_network":
                self.digests = [d for d in self.digests if not set(d.seqs) <= set(seqs)]
            return took

    def outcomes(self) -> dict[int, list[str]]:
        out: dict[int, list[str]] = {}
        for seqs, outcome in self.acks:
            for s in seqs:
                out.setdefault(s, []).append(outcome)
        return out


def binding(chat: int, seen_by: str | None = OWN, provider: str = "telegram") -> Binding:
    return Binding(provider=provider, subject=str(chat), label="", handle="", seen_at=AT, seen_by=seen_by,
                   created_at=AT)


def admin(*chats: int, n: int = 1) -> Participant:
    found = [binding(c) for c in chats]
    return Participant(id=n, name="", roles=["admin"], bindings=found, chat=found[0] if found else None)


def line(seq: int, *, kind: str = "evt_test_ping", variant: str = "", role: str = "admin",
         participant: int | None = None, fields: dict[str, Any] | None = None, actions: tuple[str, ...] = (),
         quiet: bool = False, live: str = "", end: bool = False, eid: int | None = None) -> Event:
    base = event(kind, variant, role, fields if fields is not None else {}, actions=actions, quiet=quiet,
                 participant=participant)
    return replace(base, seq=seq, eid=eid if eid is not None else seq, live=live, live_end=end)


def journaled(db: Any, e: Event) -> frozenset[int]:
    """Чаты, куда строка записана в журнал отправленного."""
    k = (e.seq, e.eid, str(e.kind), str(e.at))
    return journal.chats(db, [k]).get(k, frozenset())


def sent_ok(start: int = 100) -> Reply:
    """Ответ отправки: сообщение в чат запроса со следующим номером."""
    numbers = itertools.count(start)

    async def reply(tg: Tg, bot: Any, method: Any) -> Any:
        return await ok({"message_id": next(numbers), "date": 0, "chat": {"id": int(method.chat_id),
                                                                          "type": "private"}, "text": "x"})(tg, bot, method)
    return reply


def per_chat(table: dict[int, Reply], other: Reply) -> Reply:
    """Ответ по чату запроса."""
    async def reply(tg: Tg, bot: Any, method: Any) -> Any:
        return await table.get(int(method.chat_id), other)(tg, bot, method)
    return reply


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


class Rig:
    """Подставной агент, соединение бота, база, подставной Telegram и цикл (`start` — задачей)."""

    def __init__(self, sockdir: str, where: Path, tg: Tg | None = None) -> None:
        self.path = os.path.join(sockdir, "agent.sock")
        self.agent = Agent(self.path)
        self.queue = Queue()
        eq = self.agent.module("notify.eventq", _narrow(eventq_api.Api, "wait", "waiting", "ack"))
        eq.answer_with("wait", self.queue.wait).answer_with("waiting", self.queue.waiting) \
            .answer_with("ack", self.queue.ack)
        self.identity = self.agent.module("identity", _narrow(identity_api.Api, "get", "admin"))
        self.backups = self.agent.module("backups", _narrow(backups_api.Api, "open"))
        self.tg = tg or Tg().on("sendMessage", sent_ok()).on("editMessageText", sent_ok(900)) \
            .on("sendDocument", sent_ok(500)).on("editMessageReplyMarkup", ok(True))
        self.clock = Clock()
        self.pace = Pace(clock=self.clock, sleep=self.clock.sleep)
        self.forgot: list[str | None] = []
        self.relooked: list[int] = []                    # сколько сообщений ушло к моменту каждой сверки вкладки
        self.rezoned = 0
        self.where = where
        self.task: asyncio.Task[None] | None = None

    async def _rezone(self) -> None:
        self.rezoned += 1

    async def __aenter__(self) -> "Rig":
        if not self.identity.programmed("admin"):
            self.identity.answer("admin", admin(77))         # по умолчанию — администратор с одним чатом
        await self.agent.start()
        self.db = open_store(self.where)
        port = UiPort(asyncio.get_running_loop(), db=self.db, bot=INFO.bot_id, sessions=lambda: Tg())
        port.named(INFO)
        self.link = Link(port, path=self.path, pause=(0.01, 0.05), ride=0.3)
        await self.link.start()
        self.bot = Bot(TOKEN, session=self.tg)
        self.loop = Loop(self.link, self.bot, self.db, pace=self.pace, forget=self.forgot.append,
                         rezone=self._rezone, relook=self._relook, username=lambda: INFO.username, pause=(0.01, 0.05),
                         net=Backoff(rnd=lambda: 0.5))
        return self

    async def _relook(self) -> None:
        self.relooked.append(len(self.tg.sent))

    def start(self) -> asyncio.Task[None]:
        self.task = asyncio.ensure_future(self.loop.run())
        return self.task

    async def __aexit__(self, *exc: object) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        await self.link.close()
        await self.agent.stop()
        self.db.close()

    def by(self, op: str) -> list[str | None]:
        return [a for o, a in self.agent.actors if o == op]

    def sends(self, method: str = "sendMessage") -> list[Any]:
        return [m for m in self.tg.sent if m.__api_method__ == method]


__all__ = ["OWN", "Queue", "Rig", "admin", "binding", "journaled", "line", "per_chat", "sent_ok"]
