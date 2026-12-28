"""Процесс бота: части привета и фона вокруг цикла очереди событий — имя для ссылок, главная обещания перезапуска с
чистым диалогом, сбой фоновой задачи, пояс показа для цикла.

Цена ошибки: Telegram, на минуту переставший отвечать, превращает ссылки уведомлений в текст; главная после
перезапуска под незакрытым диалогом ждёт ввода прежнего шага; упавшая фоновая задача молчит до сборки мусора;
пояс, не полученный по сигналу, считается полученным — сигнал второй раз не придёт.
"""
from __future__ import annotations

import asyncio
import gc
import json
import logging
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from aiogram import Bot, Dispatcher

from awgbot.agent.access.model import Who
from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.bot import main as bot_main
from awgbot.bot import zone as bot_zone
from awgbot.bot.place import Place
from awgbot.bot.store import meta, open_store
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot.test_main import TOKEN, WHO, ZONE, Stand, _down, _queue, _sending
from tests5.kit.tg import Tg


def _info(username: str) -> AdapterInfo:
    return AdapterInfo(provider="telegram", bot_id=4242 if username else None, username=username, name="",
                       ok=bool(username), why="" if username else "unreachable")


def test_links_keep_the_last_known_bot_name():
    class UiPort:
        info = _info("awg_DUMMY_bot")

        def identity(self) -> AdapterInfo:
            return self.info
    port = UiPort()
    name = bot_main._last_name(port)
    assert name() == "awg_DUMMY_bot"
    port.info = _info("")                                # Telegram перестал отвечать
    assert name() == "awg_DUMMY_bot", "ссылки остаются ссылками"
    port.info = _info("awg_NEW_bot")
    assert name() == "awg_NEW_bot"


async def test_the_restart_main_screen_clears_the_dialog_of_the_chat(tmp_path):
    shown: list[Place] = []
    quiet: list[bool] = []

    class Access:
        async def whoami(self) -> Who:
            return replace(WHO, roles=["admin"])

    class Link:
        def of(self, api: Any, name: str) -> Access:
            return Access()

    async def main(bot: Any, place: Place, *, silent: bool, **data: Any) -> None:
        shown.append(place)
        quiet.append(silent)
    dp = Dispatcher()
    dp["link"] = Link()
    db = open_store(tmp_path)
    bot = Bot(TOKEN, session=Tg())
    try:
        ctx = dp.fsm.get_context(bot, chat_id=77, user_id=77)
        await ctx.set_state("DUMMY:step")
        await ctx.set_data({"x": 1})
        await bot_main._panel(dp, db, main)(bot, Place(77))
        assert shown == [Place(77)]
        assert await ctx.get_state() is None and await ctx.get_data() == {}, "главная — новый вход, как /start"
        await bot_main._panel(dp, db, main)(bot, Place(77), silent=True)
        assert quiet == [False, True]
    finally:
        db.close()


async def test_a_failing_background_task_is_logged_by_class_and_retrieved(caplog):
    side: set[asyncio.Task[Any]] = set()

    async def broken() -> None:
        raise ValueError("DUMMY-secret")
    loop = asyncio.get_running_loop()
    unretrieved: list[Any] = []
    loop.set_exception_handler(lambda _loop, ctx: unretrieved.append(ctx))
    try:
        with caplog.at_level(logging.WARNING, logger="awgbot.bot"):
            task = bot_main._aside(side, broken())
            await asyncio.gather(task, return_exceptions=True)
            await asyncio.sleep(0)
            del task
            gc.collect()
        assert side == set()
        assert "ValueError" in caplog.text and "DUMMY" not in caplog.text
        assert unretrieved == []
    finally:
        loop.set_exception_handler(None)


async def test_the_zone_for_the_loop_raises_and_elsewhere_keeps_the_last_known(tmp_path):
    class Settings:
        async def zone(self) -> Any:
            raise ConnectionError("DUMMY")
    db = open_store(tmp_path)
    try:
        assert await bot_zone.pull(Settings(), db) is None
        with pytest.raises(ConnectionError):
            await bot_zone.pull(Settings(), db, strict=True)
    finally:
        db.close()


async def test_a_settings_signal_without_a_zone_comes_again(sockdir):
    s = Stand(sockdir, _sending())
    q = _queue(s)
    s.settings.reset("zone").refuse("zone", "failed", {"why": "DUMMY"})
    await s.agent.start()
    try:
        s.run()
        await until(lambda: len(q.waits) >= 1)
        q.signal(1, "sig_settings_changed", json.dumps({"keys": ["timezone"]}))
        await until(lambda: len(q.waits) >= 4)
        assert set(q.waits) == {0}, "пояс не получен — номер не поднят"
        s.settings.reset("zone").answer("zone", ZONE)
        await until(lambda: 1 in q.waits)
    finally:
        await _down(s)


class _Slots:
    """Перечень слотов агента: ответы по очереди, исключение — отказ."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)

    async def list(self) -> Any:
        got = self.answers.pop(0)
        if isinstance(got, Exception):
            raise got
        return got


class _Routing:
    """`routing.engine` неразвёрнутого доступа: признак решают слоты."""

    async def engine(self) -> Any:
        return SimpleNamespace(provisioned=False)


def _at(slots: _Slots) -> Any:
    """Соединение, за которым модуль слотов и неразвёрнутый доступ."""
    return SimpleNamespace(of=lambda _api, name: {"slots": slots, "routing": _Routing()}[name])


async def test_the_gateways_mark_follows_the_slot_list_and_a_refusal_keeps_the_last_known(tmp_path):
    db = open_store(tmp_path)
    try:
        assert await bot_main._gateways(_at(_Slots([])), db) is False and meta.gateways(db) is False
        assert await bot_main._gateways(_at(_Slots(["DUMMY-slot"])), db) is True and meta.gateways(db) is True
        assert await bot_main._gateways(_at(_Slots(["DUMMY-slot", "DUMMY-slot"])), db) is False, "не сменился"
        assert await bot_main._gateways(_at(_Slots(ConnectionError("DUMMY"))), db) is False
        assert meta.gateways(db) is True, "отказ чтения — остаётся последний известный"
        assert await bot_main._gateways(_at(_Slots([])), db) is True and meta.gateways(db) is False
    finally:
        db.close()


@pytest.mark.parametrize("who, viewer", [(replace(WHO, roles=["admin"]), False),
                                         (replace(WHO, roles=["user"], state="active"), True)], ids=["admin", "user"])
async def test_the_restart_main_screen_gets_the_marks_of_the_entry(tmp_path, who, viewer):
    got: list[dict[str, Any]] = []

    class Access:
        async def whoami(self) -> Who:
            return who

    class Link:
        def of(self, api: Any, name: str) -> Access:
            return Access()

    async def main(bot: Any, place: Place, **data: Any) -> None:
        got.append(data)
    dp = Dispatcher()
    dp["link"] = Link()
    db = open_store(tmp_path)
    try:
        meta.set_gateways(db, True)
        await bot_main._panel(dp, db, main)(Bot(TOKEN, session=Tg()), Place(77))
        assert [(d["clock"].viewer, d["gateways"]) for d in got] == [(viewer, True)]
    finally:
        db.close()
