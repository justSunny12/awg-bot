"""Отметка жизни по Telegram (`bot/tg/alive.py`): первый удачный ответ на опрос — `updates.alive("telegram")`
от имени цикла бота, один раз на процесс, своей задачей — ответ опроса её не ждёт; отказ опроса — не признак
жизни; агент не принял — повтор на следующем ответе, строка журнала — раз на причину. Подставной агент на
настоящем сокете, подставная сессия Bot API.

Цена ошибки: без отметки сторож откатывает каждое обновление с включённым адаптером; отметка по `getMe` или по
отказу опроса пропустила бы процесс, который до опроса не дошёл.
"""
from __future__ import annotations

import asyncio
import os

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramNetworkError, TelegramUnauthorizedError

from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.updates import api as updates_api
from awgbot.bot.agent import Link
from awgbot.bot.api import Port
from awgbot.bot.tg.alive import Alive
from tests5.bot._agent import Agent, sockdir, until  # noqa: F401 — фикстура
from tests5.kit.tg import Tg, net, ok, unauthorized

ME = {"id": 4242, "is_bot": True, "first_name": "Alpha", "username": "alpha_bot"}


class Stand:
    def __init__(self, sockdir: str, tg: Tg) -> None:
        self.agent = Agent(os.path.join(sockdir, "agent.sock"), caps=("server", "updates"))
        self.updates = self.agent.module("updates", updates_api.Api)
        self.tg = tg
        port = Port(asyncio.get_running_loop(), sessions=Tg)
        port.named(AdapterInfo(provider="telegram", bot_id=4242, username="alpha_bot", name="Alpha", ok=True))
        self.link = Link(port, path=self.agent.path, pause=(0.01, 0.05), ride=0.3)
        self.alive = Alive(self.link)
        tg.middleware(self.alive)
        self.bot = Bot("4242:" + "DUMMY" * 5, session=tg)

    async def __aenter__(self) -> Stand:
        await self.agent.start()
        await self.link.start()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.alive.close()
        await self.link.close()
        await self.agent.stop()

    def marks(self) -> list[str | None]:
        return [a for op, a in self.agent.actors if op == "updates.alive"]


async def test_the_first_answer_to_polling_marks_once_as_the_bot_cycle(sockdir):
    tg = Tg().on("getUpdates", ok([])).on("getMe", ok(ME))
    async with Stand(sockdir, tg) as s:
        s.updates.answer("alive", True)
        await s.bot.get_me()
        assert s.marks() == [], "getMe — не опрос: отметки нет"
        for _ in range(3):
            await s.bot.get_updates()
        await until(lambda: s.alive.done and not s.alive.in_flight)
        assert s.marks() == ["adapter:telegram"], "одна отметка на процесс, от имени цикла бота"
        assert s.updates.calls_of("alive") == [{"reason": "telegram"}]
        assert s.agent.keys == [], "отметка — без ключа действия"
        assert s.alive.done


@pytest.mark.parametrize("refusal", [net(connect=True), unauthorized()])
async def test_a_refused_poll_is_not_a_sign_of_life(sockdir, refusal):
    tg = Tg().on("getUpdates", refusal, ok([]))
    async with Stand(sockdir, tg) as s:
        s.updates.answer("alive", True)
        with pytest.raises((TelegramNetworkError, TelegramUnauthorizedError)):
            await s.bot.get_updates()
        assert s.marks() == [] and not s.alive.done and not s.alive.in_flight
        await s.bot.get_updates()
        await until(lambda: s.alive.done)
        assert s.marks() == ["adapter:telegram"]


async def test_an_agent_that_did_not_take_the_mark_is_asked_again_on_the_next_answer(sockdir):
    tg = Tg().on("getUpdates", ok([]))
    async with Stand(sockdir, tg) as s:
        s.updates.refuse("alive", "busy", {"why": "lock"}).answer("alive", True)
        assert await s.bot.get_updates() == [], "отказ агента не ломает ответ опроса"
        await until(lambda: len(s.marks()) == 1 and not s.alive.in_flight)
        assert not s.alive.done
        await s.bot.get_updates()
        await until(lambda: s.alive.done)
        await s.bot.get_updates()
        assert len(s.marks()) == 2


async def test_without_the_agent_the_poll_answer_still_comes_and_the_mark_waits(sockdir):
    tg = Tg().on("getUpdates", ok([]))
    async with Stand(sockdir, tg) as s:
        s.updates.answer("alive", True)
        await s.agent.stop()
        await until(lambda: s.link.held() is None)
        assert await s.bot.get_updates() == []
        assert s.alive.in_flight, "ответ опроса пришёл, пока отметка ждёт агента"
        await until(lambda: not s.alive.in_flight)
        assert not s.alive.done
        await s.agent.start()
        await until(lambda: s.link.held() is not None)
        await s.bot.get_updates()
        await until(lambda: s.alive.done)
        assert s.marks() == ["adapter:telegram"]


async def test_a_repeated_refusal_is_said_once_per_reason(sockdir, caplog):
    tg = Tg().on("getUpdates", ok([]))
    async with Stand(sockdir, tg) as s:
        s.updates.refuse("alive", "busy", {"why": "lock"})
        for n in range(1, 4):
            await s.bot.get_updates()
            await until(lambda n=n: len(s.marks()) == n and not s.alive.in_flight)
        assert caplog.text.count("busy") == 1 and not s.alive.done
