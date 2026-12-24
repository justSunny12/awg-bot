"""Обвязка тестов живых сообщений, окон итогов и обещания перезапуска: подставной Telegram, темп с подставными
часами, подставной агент с одним чтением (`identity.get`) — по журналу его вызовов видно, от чьего имени читали."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
from dataclasses import replace
from typing import Any

import pytest
from aiogram import Bot

from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Participant
from awgbot.agent.notify.eventq.model import Event
from awgbot.bot.agent import Link
from awgbot.bot.api import UiPort
from awgbot.bot.store import open_store
from awgbot.bot.tg.pace import Pace
from tests5.bot._agent import Agent
from tests5.bot.events._kit import event
from tests5.kit.tg import Tg

TOKEN = "4242:" + "DUMMY" * 5
INFO = AdapterInfo(provider="telegram", bot_id=4242, username="alpha_bot", name="Alpha", ok=True)
AT = "2026-11-05T14:05:00+03:00"


class Clock:
    """Часы темпа: сон двигает их сразу — тест не ждёт настоящего времени."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += max(0.0, float(seconds))
        await asyncio.sleep(0)


def pace() -> Pace:
    clock = Clock()
    return Pace(clock=clock, sleep=clock.sleep)


def msg(mid: int, chat: int = 77) -> dict[str, Any]:
    return {"message_id": mid, "date": 0, "chat": {"id": chat, "type": "private"}, "text": "x"}


def bot(tg: Tg) -> Bot:
    return Bot(TOKEN, session=tg)


def line(key: str, seq: int = 1, *, end: bool = False, quiet: bool = False, at: str = AT,
         actions: tuple[str, ...] = ()) -> Event:
    return replace(event("evt_x", fields={}, actions=actions, quiet=quiet), seq=seq, eid=seq, live=key,
                   live_end=end, at=at)


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path)
    yield d
    d.close()


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


def who(participant: int) -> Participant:
    return Participant(id=participant, name="", roles=[], bindings=[], chat=None)


class Rig:
    """Подставной агент и настоящее соединение бота к нему."""

    def __init__(self, sockdir: str) -> None:
        self.path = os.path.join(sockdir, "agent.sock")
        self.agent = Agent(self.path)
        self.identity = self.agent.module("identity", _narrow(identity_api.Api, "get"))
        self.link: Link | None = None

    async def __aenter__(self) -> "Rig":
        await self.agent.start()
        port = UiPort(asyncio.get_running_loop(), db=open_store(Path(self.path).parent / "ui"), bot=INFO.bot_id,
                    sessions=lambda: Tg())
        port.named(INFO)
        self.link = Link(port, path=self.path, pause=(0.01, 0.05))
        await self.link.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        assert self.link is not None
        await self.link.close()
        await self.agent.stop()

    async def read(self) -> None:
        """Одно чтение содержимого — так построитель и главная читают для показа."""
        assert self.link is not None
        await self.link.of(identity_api.Api, "identity").get(1)

    def by(self, op: str) -> list[str | None]:
        return [a for o, a in self.agent.actors if o == op]


__all__ = ["AT", "Clock", "Rig", "bot", "db", "line", "msg", "pace", "who"]


def windows(db) -> list[tuple[int, int]]:
    """Окна итогов с живой кнопкой (чат, сообщение), от давних к новым — как их помнит таблица `ui_report`."""
    with db.read() as cur:
        return [(int(c), int(m)) for c, m in cur.execute("SELECT chat, message FROM ui_report ORDER BY rowid")]
