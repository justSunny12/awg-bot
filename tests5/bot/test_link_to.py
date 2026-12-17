"""Адресат у вызова бота (`bot/agent.py`): заглушка `link.of(Api, "модуль", to=слот)` и пачка `link.batch(…, to=слот)`
несут слот шлюза в конверте; заглушка без адресата — нет. Подставной агент на настоящем сокете отдаёт запросы с
адресатом своему крюку (`tests5/bot/_agent.py`, `targets`).

Цена ошибки: нажатие во вкладке шлюза уходит агенту сервера без адресата — и исполняется на сервере (та же операция
есть у обоих); карточка шлюза — пачка — уходит без адресата или по запросу на слово.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

from awgbot.agent.access import api as access_api
from awgbot.agent.access.model import Who
from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.settings import api as settings_api
from awgbot.agent.settings.model import Zone
from awgbot.bot.agent import Link, acting
from awgbot.bot.api import UiPort
from awgbot.bot.store import open_store
from tests5.bot._agent import Agent, sockdir  # noqa: F401 — фикстура
from tests5.kit.tg import Tg

INFO = AdapterInfo(provider="telegram", bot_id=4242, username="alpha_bot", name="Alpha", ok=True)
WHO = Who(actor="telegram:42", participant=None, roles=[], profile=None, holder=None, held=[], name="", state="none")
ZONE = Zone(name="UTC", source="host", host="UTC")


def _agent(sockdir: str) -> Agent:
    agent = Agent(os.path.join(sockdir, "agent.sock"), caps=("server", "access"))
    agent.module("access", access_api.Api).answer("whoami", WHO)
    agent.module("settings", settings_api.Api).answer("zone", ZONE)
    return agent


def _link(sockdir: str) -> Link:
    port = UiPort(asyncio.get_running_loop(), db=open_store(Path(sockdir) / "ui"), bot=INFO.bot_id, sessions=Tg)
    port.named(INFO)
    return Link(port, path=os.path.join(sockdir, "agent.sock"), pause=(0.01, 0.05))


async def test_a_stub_with_a_target_carries_it_and_a_plain_stub_does_not(sockdir):
    agent = _agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        with acting("telegram:42"):
            assert await link.of(access_api.Api, "access", to=3).whoami() == WHO
            assert await link.of(access_api.Api, "access").whoami() == WHO
        assert agent.targets == [[("access.whoami", 3)]], "адресат потерян или ушёл у вызова без адресата"
        assert link.of(access_api.Api, "access", to=3) is not link.of(access_api.Api, "access")
    finally:
        await link.close()
        await agent.stop()


async def test_a_batch_with_a_target_is_one_line_to_that_slot(sockdir):
    agent = _agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        access, settings = link.of(access_api.Api, "access"), link.of(settings_api.Api, "settings")
        with acting("telegram:42"):
            got = await link.batch(access.whoami.call(), settings.zone.call(), to=5)
        assert got == [WHO, ZONE]
        assert agent.targets == [[("access.whoami", 5), ("settings.zone", 5)]], "пачка ушла не одной строкой слоту"
    finally:
        await link.close()
        await agent.stop()
