"""Приём ждущей части интерфейса (`bot/uipart.py`): после привета бот берёт часть у агента и называет исход.

Цена ошибки: часть, которую никто не берёт, лежит у агента вечно, а живое меню прежнего хоста не гаснет —
дублируется; исход, названный без приёма, — агент убирает файл, и часть потеряна; сбой агента на шаге без повтора —
то же; вызовы от имени человека — служебное мимо прав.
"""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
import sqlite3

import pytest

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import UiLoaded, UiPart
from awgbot.proto import fdio
from awgbot.proto.types import UiPrint
from awgbot.bot import uipart
from awgbot.bot.agent import SELF, Link
from awgbot.bot.api import UiPort
from awgbot.bot.place import Place
from awgbot.bot.store import nav, open_store, part
from awgbot.proto.errors import ApiError
from tests5.bot._agent import Agent, sockdir, until  # noqa: F401 — фикстура
from tests5.bot._live import INFO
from tests5.kit.tg import Tg

PRINT = UiPrint("ab" * 16)
BOT = 4242
assert INFO.bot_id == BOT


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


def _part(where: Path, menu: int = 12) -> bytes:
    d = open_store(where)
    try:
        nav.touch(d, Place(77), menu)
        return part.export(d, INFO.bot_id)
    finally:
        d.close()


class Rig:
    def __init__(self, sockdir: str, data: bytes | None) -> None:
        self.path = os.path.join(sockdir, "agent.sock")
        self.agent = Agent(self.path)
        self.tg = self.agent.module("channels.telegram",
                                    _narrow(telegram_api.Api, "ui_pending", "ui_take", "ui_taken"))
        self.data = data
        self.fail_take = 0                                       # столько первых `ui_take` агент не ответит
        self.tg.answer_with("ui_pending", lambda: None if self.data is None else UiPart(print=PRINT))
        self.tg.answer_with("ui_take", self._take)
        self.tg.answer_with("ui_taken", lambda print, loaded: None)
        self.db = open_store(Path(sockdir) / "ui")
        self.port = UiPort(asyncio.get_running_loop(), db=self.db, bot=BOT, sessions=Tg)
        self.port.named(INFO)
        self.link = Link(self.port, path=self.path, pause=(0.01, 0.05))

    def _take(self, print: str) -> int:
        if self.fail_take:
            self.fail_take -= 1
            raise ApiError("unavailable", {"why": "DUMMY"})
        assert self.data is not None
        return fdio.fd_of(self.data)

    async def __aenter__(self) -> "Rig":
        await self.agent.start()
        await self.link.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.link.close()
        await self.agent.stop()
        self.db.close()

    def ops(self) -> list[str]:
        return [o for o, _ in self.agent.actors if o.startswith("channels.telegram.")]

    def taken(self) -> list[tuple[str, UiLoaded]]:
        return [(c["print"], c["loaded"]) for c in self.tg.calls_of("ui_taken")]


async def test_a_waiting_part_is_taken_and_its_outcome_named(sockdir, tmp_path):
    async with Rig(sockdir, _part(tmp_path)) as rig:
        assert await uipart.pull(rig.link, rig.db, BOT) == UiLoaded(why="")
        assert nav.live(rig.db, Place(77)) == 12
        assert rig.ops() == ["channels.telegram.ui_pending", "channels.telegram.ui_take",
                             "channels.telegram.ui_taken"]
        assert rig.taken() == [(PRINT, UiLoaded(why=""))]
        assert {a for o, a in rig.agent.actors if o.startswith("channels.telegram.")} == {SELF}


async def test_a_part_of_another_format_is_named_format(sockdir):
    async with Rig(sockdir, b"not a part") as rig:
        assert await uipart.pull(rig.link, rig.db, BOT) == UiLoaded(why="format")
        assert rig.taken() == [(PRINT, UiLoaded(why="format"))]
        assert nav.live(rig.db, Place(77)) is None


async def test_a_part_over_the_limit_is_named_format(sockdir, monkeypatch):
    monkeypatch.setattr(uipart, "PART_MAX", 4)
    async with Rig(sockdir, b"0123456789") as rig:
        assert await uipart.pull(rig.link, rig.db, BOT) == UiLoaded(why="format")
        assert rig.taken() == [(PRINT, UiLoaded(why="format"))]


async def test_nothing_waits_one_question(sockdir):
    async with Rig(sockdir, None) as rig:
        assert await uipart.pull(rig.link, rig.db, BOT) is None
        assert rig.ops() == ["channels.telegram.ui_pending"]


async def test_an_agent_that_did_not_answer_leaves_the_part_for_the_next_time(sockdir, tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    async with Rig(sockdir, _part(tmp_path)) as rig:
        rig.fail_take = 1
        assert await uipart.pull(rig.link, rig.db, BOT) is None
        assert rig.taken() == [] and nav.live(rig.db, Place(77)) is None
        assert "unavailable" in caplog.text and "DUMMY" not in caplog.text
        assert await uipart.pull(rig.link, rig.db, BOT) == UiLoaded(why="")
        assert rig.taken() == [(PRINT, UiLoaded(why=""))] and nav.live(rig.db, Place(77)) == 12


async def test_the_next_connection_takes_what_the_previous_could_not(sockdir, tmp_path):
    rig = Rig(sockdir, _part(tmp_path))
    rig.fail_take = 1
    pulls: list[asyncio.Task[UiLoaded | None]] = []
    rig.link.on_connect(lambda: pulls.append(asyncio.ensure_future(uipart.pull(rig.link, rig.db, BOT))))
    async with rig:
        await until(lambda: len(pulls) == 1 and pulls[0].done())
        assert pulls[0].result() is None and rig.taken() == []
        await rig.agent.stop()
        await rig.agent.start()
        await until(lambda: len(pulls) == 2 and pulls[1].done())
        assert pulls[1].result() == UiLoaded(why="")
        assert rig.taken() == [(PRINT, UiLoaded(why=""))] and nav.live(rig.db, Place(77)) == 12


async def test_a_part_of_another_bot_is_accepted_without_laying_anything(sockdir, tmp_path):
    async with Rig(sockdir, _part(tmp_path)) as rig:
        assert await uipart.pull(rig.link, rig.db, 1) == UiLoaded(why="")
        assert rig.taken() == [(PRINT, UiLoaded(why=""))]
        assert nav.live(rig.db, Place(77)) is None


async def test_without_the_own_number_nothing_is_asked_and_the_part_waits(sockdir, tmp_path):
    async with Rig(sockdir, _part(tmp_path)) as rig:
        assert await uipart.pull(rig.link, rig.db, None) is None
        assert rig.ops() == [] and rig.taken() == []


async def test_a_refusal_of_the_base_names_no_outcome_and_the_next_time_takes_the_part(sockdir, tmp_path, caplog,
                                                                                       monkeypatch):
    caplog.set_level(logging.WARNING)
    load = part.load

    def broken(*args: object) -> UiLoaded:
        raise sqlite3.OperationalError("database or disk is full DUMMY")

    async with Rig(sockdir, _part(tmp_path)) as rig:
        monkeypatch.setattr(part, "load", broken)
        with pytest.raises(sqlite3.OperationalError):
            await uipart.pull(rig.link, rig.db, BOT)
        assert rig.taken() == [] and nav.live(rig.db, Place(77)) is None
        assert "OperationalError" in caplog.text and "DUMMY" not in caplog.text
        monkeypatch.setattr(part, "load", load)
        assert await uipart.pull(rig.link, rig.db, BOT) == UiLoaded(why="")
        assert rig.taken() == [(PRINT, UiLoaded(why=""))] and nav.live(rig.db, Place(77)) == 12
