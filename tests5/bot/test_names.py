"""Такт имён Telegram-аккаунтов (`bot/names.py`) против подставного агента на настоящем сокете и подставного
Telegram: привязки из `identity.stale` получают имя из `get_chat`, отказ одного не останавливает остальных,
пустое имя и не номер аккаунта — без вызова агента, `label_refresh` — от актора `adapter:telegram` без ключа;
такт — на старте и в 04:30 + до 30 минут; у бота шлюза такта имён нет.

Цена ошибки: молчащие люди навсегда со старым именем в ссылках; один заблокировавший бота человек
останавливает обновление всех; пустое имя затирает известное; действие под ключом обновления конфликтует с
повтором; лишние запросы к Telegram с бота шлюза.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from typing import Any

import pytest
from aiogram import Bot
from aiogram.types import Chat

from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import BindingRef
from awgbot.bot import main, names
from awgbot.bot.agent import Link
from awgbot.bot.api import UiPort
from awgbot.bot.store import open_store
from awgbot.bot.store import expiry
from tests5.bot._agent import Agent, sockdir  # noqa: F401 — фикстура
from tests5.bot._chat import TOKEN, Tg, forbidden
from tests5.kit.tg import Tg as KitTg

NOW = datetime(2026, 11, 20, 4, 40, tzinfo=timezone.utc)
INFO = AdapterInfo(provider="telegram", bot_id=4242, username="alpha_bot", name="Alpha", ok=True)


class Named(Tg):
    """Подставной Telegram с ответом `getChat`: аккаунт → поля чата или отказ."""

    def __init__(self, people: dict[int, Any]) -> None:
        super().__init__()
        self.people = people

    def _getChat(self, m: Any) -> Chat:
        one = self.people[int(m.chat_id)]
        if callable(one):
            raise one(m)
        return Chat(id=int(m.chat_id), type="private", **one)


def ref(subject: str) -> BindingRef:
    return BindingRef(provider="telegram", subject=subject, label="", handle="")


async def rig(sockdir: str, refs: list[BindingRef], people: dict[int, Any]) -> tuple[Agent, Any, Link, Bot, Named]:
    path = os.path.join(sockdir, "agent.sock")
    agent = Agent(path, caps=("server",))
    ident = agent.module("identity", identity_api.Api)
    ident.answer("stale", refs).answer("label_refresh", True)
    await agent.start()
    port = UiPort(asyncio.get_running_loop(), db=open_store(Path(sockdir) / "ui"), bot=INFO.bot_id,
                sessions=lambda: KitTg())
    port.named(INFO)
    link = Link(port, path=path, pause=(0.01, 0.05))
    await link.start()
    tg = Named(people)
    return agent, ident, link, Bot(TOKEN, session=tg), tg


async def close(agent: Agent, link: Link) -> None:
    await link.close()
    await agent.stop()


async def test_stale_bindings_get_the_name_from_get_chat_and_one_refusal_does_not_stop_the_rest(sockdir):
    people = {101: {"first_name": "Анна", "last_name": "Ли", "username": "anna"}, 102: forbidden,
              103: {"username": "solo"}}
    agent, ident, link, bot, tg = await rig(sockdir, [ref("101"), ref("102"), ref("103")], people)
    try:
        assert await names.refresh(bot, link, now=NOW) == 2
        stale = ident.calls_of("stale")
        assert len(stale) == 1 and stale[0]["provider"] == "telegram" and stale[0]["limit"] == names.LIMIT == 500
        assert stale[0]["before"] == expiry.iso(NOW - timedelta(days=7))
        got = [(c["subject"], c["label"], c["handle"]) for c in ident.calls_of("label_refresh")]
        assert got == [("101", "Анна Ли", "anna"), ("103", "solo", "solo")]
        assert [n for n, _ in tg.calls] == ["getChat"] * 3
    finally:
        await close(agent, link)


async def test_label_refresh_goes_from_the_adapter_without_a_key(sockdir):
    agent, ident, link, bot, tg = await rig(sockdir, [ref("101")], {101: {"first_name": "A"}})
    try:
        await names.refresh(bot, link, now=NOW)
        actors = {a for op, a in agent.actors if "label_refresh" in op or "stale" in op}
        assert actors == {"adapter:telegram"} and agent.keys == []
    finally:
        await close(agent, link)


async def test_an_empty_name_or_a_non_numeric_subject_does_not_call_the_agent(sockdir):
    agent, ident, link, bot, tg = await rig(sockdir, [ref("101"), ref("alice")], {101: {}})
    try:
        assert await names.refresh(bot, link, now=NOW) == 0
        assert ident.calls_of("label_refresh") == [] and [n for n, _ in tg.calls] == ["getChat"]
    finally:
        await close(agent, link)


async def test_long_names_are_cut_to_the_contract_limits(sockdir):
    agent, ident, link, bot, tg = await rig(sockdir, [ref("101")], {101: {"first_name": "Я" * 130,
                                                                        "username": "u" * 70}})
    try:
        await names.refresh(bot, link, now=NOW)
        call = ident.calls_of("label_refresh")[0]
        assert len(call["label"]) == 128 and len(call["handle"]) == 64
    finally:
        await close(agent, link)


async def test_an_agent_refusal_of_stale_waits_for_the_next_tick(sockdir):
    agent, ident, link, bot, tg = await rig(sockdir, [], {})
    ident.refuse("stale", "failed")
    try:
        assert await names.refresh(bot, link, now=NOW) == 0 and tg.calls == []
    finally:
        await close(agent, link)


def test_the_names_tick_runs_at_start_and_at_0430_plus_up_to_30_minutes():
    daily = names.tick(object(), object())                                       # type: ignore[arg-type]
    assert (daily.name, daily.at, daily.spread_s, daily.startup) == ("tg_names", (4, 30), 1800, (0.0, 0.0))


@pytest.mark.parametrize("role, want", [("server", ["listsnap", "tg_names"]), ("gateway", ["listsnap"])])
def test_only_the_server_runs_the_names_tick(role, want):
    got = main._ticks(role, object(), object(), object())                        # type: ignore[arg-type]
    assert [d.name for d in got] == want
    snap = got[0]
    assert (snap.at, snap.spread_s, snap.startup) == ((0, 1), 300, (30.0, 120.0))
