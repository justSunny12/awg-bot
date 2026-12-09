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
from pathlib import Path

import pytest
from aiogram import Bot, Dispatcher
from aiogram.exceptions import ClientDecodeError, TelegramNetworkError, TelegramServerError, TelegramUnauthorizedError

from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.updates import api as updates_api
from awgbot.bot.agent import Link
from awgbot.bot.api import UiPort, ask
from awgbot.bot.store import open_store
from awgbot.bot.tg.alive import UNREACHABLE_STREAK, Alive
from awgbot.bot.tg.poll import Poller
from tests5.bot._agent import Agent, sockdir, until  # noqa: F401 — фикстура
from tests5.kit.tg import ME, Tg, _answer, net, not_found, ok, unauthorized

OK = AdapterInfo(provider="telegram", bot_id=4242, username="alpha_bot", name="Alpha", ok=True)
UNREACHABLE = AdapterInfo(provider="telegram", bot_id=None, username="", name="", ok=False, why="unreachable")


class Stand:
    def __init__(self, sockdir: str, tg: Tg, start: AdapterInfo | None = None) -> None:
        self.agent = Agent(os.path.join(sockdir, "agent.sock"), caps=("server", "updates"))
        self.updates = self.agent.module("updates", updates_api.Api)
        self.tg = tg
        port = UiPort(asyncio.get_running_loop(), db=open_store(Path(sockdir) / "ui"), bot=4242, sessions=Tg)
        port.named(start or OK)
        self.link = Link(port, path=self.agent.path, pause=(0.01, 0.05), ride=0.3)
        self.port = port
        self.alive = Alive(self.link, port)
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


# ── связь с Telegram: только смены ───────────────────────────────────────────

class Words:
    """Порт, считающий слова о Telegram (`named`)."""

    def __init__(self, port: UiPort) -> None:
        self.said: list[str] = []
        real = port.named

        def named(info: AdapterInfo) -> None:
            self.said.append("ok" if info.ok else info.why)
            real(info)
        port.named = named                                              # type: ignore[method-assign]


async def _poll(s: Stand, n: int = 1) -> None:
    for _ in range(n):
        try:
            await s.bot.get_updates()
        except (TelegramNetworkError, TelegramServerError, TelegramUnauthorizedError, ClientDecodeError):
            pass


def _server_error():
    return _answer(502, {"ok": False, "error_code": 502, "description": "Bad Gateway"})


def _front_page(status: int = 502):
    """Ответ фронта не JSON — HTML-страница при 5xx."""
    async def reply(tg, bot, method):
        return tg.check_response(bot=bot, method=method, status_code=status, content="<html>Bad Gateway</html>")
    return reply


async def test_failures_in_a_row_then_the_first_success_say_ok_without_a_new_getme(sockdir):
    fails = [net(connect=True), net(connect=False), _server_error()][:UNREACHABLE_STREAK]
    tg = Tg().on("getUpdates", *fails, ok([])).on("getMe", ok(ME))
    async with Stand(sockdir, tg) as s:
        s.updates.answer("alive", True)
        words = Words(s.port)
        await s.bot.me()                                  # подъём опроса: getMe своего токена, aiogram его помнит
        assert words.said == []
        await _poll(s, UNREACHABLE_STREAK - 1)
        assert words.said == [] and s.port.identity().ok, "обрыв длинного опроса выдан за «не отвечает»"
        await _poll(s)
        assert words.said == ["unreachable"]
        await _poll(s, 3)
        await until(lambda: not s.alive.asking)
        assert words.said == ["unreachable", "ok"], "связь вернулась — слово не сменилось или сказано дважды"
        assert tg.names().count("getMe") == 1, "возврат связи сходил в сеть за getMe"
        assert s.port.identity() == OK


async def test_unreachable_at_start_turns_ok_on_the_first_answer_of_polling(sockdir):
    tg = Tg().on("getUpdates", ok([])).on("getMe", ok(ME))
    async with Stand(sockdir, tg, start=UNREACHABLE) as s:
        s.updates.answer("alive", True)
        words = Words(s.port)
        await _poll(s, 3)
        await until(lambda: not s.alive.asking)
        assert words.said == ["ok"] and tg.names().count("getMe") == 1
        assert s.port.identity() == OK


@pytest.mark.parametrize("refusal", [unauthorized(), not_found()], ids=["401", "404"])
async def test_a_refused_token_is_said_once(sockdir, refusal):
    tg = Tg().on("getUpdates", refusal)
    async with Stand(sockdir, tg) as s:
        words = Words(s.port)
        for _ in range(3):
            with pytest.raises(Exception):
                await s.bot.get_updates()
        assert words.said == ["refused"]
        assert s.port.identity().why == "refused" and not s.port.identity().ok
        assert "getMe" not in tg.names()


async def test_the_same_answers_in_a_row_say_nothing(sockdir):
    tg = Tg().on("getUpdates", ok([]))
    async with Stand(sockdir, tg) as s:
        s.updates.answer("alive", True)
        words = Words(s.port)
        await _poll(s, 5)
        await until(lambda: s.alive.done)
        assert words.said == [] and "getMe" not in tg.names()


async def test_a_success_breaks_the_streak(sockdir):
    tg = Tg().on("getUpdates", *([net(connect=True)] * (UNREACHABLE_STREAK - 1) + [ok([])]
                                  + [net(connect=True)] * (UNREACHABLE_STREAK - 1)), ok([]))
    async with Stand(sockdir, tg) as s:
        s.updates.answer("alive", True)
        words = Words(s.port)
        await _poll(s, 2 * UNREACHABLE_STREAK)
        assert words.said == [], "неудачи, разорванные удачным ответом, сложились в «не отвечает»"


async def test_other_refusals_of_polling_change_nothing(sockdir):
    conflict = _answer(409, {"ok": False, "error_code": 409, "description": "Conflict"})
    tg = Tg().on("getUpdates", *([conflict] * (UNREACHABLE_STREAK + 1)), ok([]))
    async with Stand(sockdir, tg) as s:
        s.updates.answer("alive", True)
        words = Words(s.port)
        for _ in range(UNREACHABLE_STREAK + 1):
            with pytest.raises(Exception):
                await s.bot.get_updates()
        assert words.said == []


async def test_a_getme_success_after_unreachable_says_ok_at_once(sockdir):
    tg = Tg().on("getMe", ok(ME))
    async with Stand(sockdir, tg, start=UNREACHABLE) as s:
        words = Words(s.port)
        await s.bot.get_me()
        assert words.said == ["ok"] and s.port.identity() == OK
        assert not s.alive.asking and tg.names() == ["getMe"]


async def test_a_refused_getme_of_the_polling_is_said_once(sockdir):
    """Старт без Telegram, потом Telegram открылся и токен не принял: отказ приходит на getMe подъёма опроса."""
    tg = Tg().on("getMe", net(connect=True), unauthorized()).on("getUpdates", ok([])).on("deleteWebhook", ok(True))
    async with Stand(sockdir, tg, start=UNREACHABLE) as s:
        s.port.named(await ask(s.bot))                    # старт процесса: Telegram не ответил
        assert s.port.identity().why == "unreachable"
        words = Words(s.port)
        poller = Poller(Dispatcher(), s.bot, pause=(0.01, 0.02))
        poller.start()
        try:
            await until(lambda: tg.names().count("getMe") >= 4)
        finally:
            await poller.stop()
        assert words.said == ["refused"], "отказ подъёма опроса не сказан или сказан на каждом подъёме"
        assert s.port.identity().why == "refused" and "getUpdates" not in tg.names()


async def test_a_front_page_instead_of_json_counts_as_silence(sockdir):
    tg = Tg().on("getUpdates", _front_page())
    async with Stand(sockdir, tg) as s:
        words = Words(s.port)
        await _poll(s, UNREACHABLE_STREAK - 1)
        assert words.said == []
        await _poll(s)
        assert words.said == ["unreachable"]


async def test_any_answer_of_telegram_breaks_the_streak_and_keeps_the_word(sockdir):
    conflict = _answer(409, {"ok": False, "error_code": 409, "description": "Conflict"})
    tg = Tg().on("getUpdates", *([net(connect=True)] * (UNREACHABLE_STREAK - 1) + [conflict]
                                  + [net(connect=True)] * (UNREACHABLE_STREAK - 1)), ok([]))
    async with Stand(sockdir, tg) as s:
        s.updates.answer("alive", True)
        words = Words(s.port)
        for _ in range(2 * UNREACHABLE_STREAK - 1):
            with pytest.raises(Exception):
                await s.bot.get_updates()
        assert words.said == [], "неудачи, разорванные ответом Telegram, сложились в «не отвечает»"


async def test_a_network_failure_of_another_request_is_not_counted(sockdir):
    tg = Tg().on("sendMessage", net(connect=True))
    async with Stand(sockdir, tg) as s:
        words = Words(s.port)
        for _ in range(UNREACHABLE_STREAK + 1):
            with pytest.raises(TelegramNetworkError):
                await s.bot.send_message(1, "x")
        assert words.said == []
