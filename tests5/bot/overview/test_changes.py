"""«Что нового в доступной версии» (`handlers/admin/overview/changes`) над подставным агентом.

Цена ошибки: экран предлагает обновиться, когда агент обновление не примет, показывает список чужой версии или длинный
список роняет всё сообщение.
"""
from __future__ import annotations

import asyncio
import contextlib
import os
from pathlib import Path

import pytest

from awgbot.agent.settings import api as settings_api
from awgbot.agent.settings.model import Value
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import Blocked, Installed, Plan
from awgbot.bot import screens
from awgbot.bot.agent import Link, acting
from awgbot.bot.api import UiPort
from awgbot.bot.callbacks import UpdateCB
from awgbot.bot.handlers.admin.overview import changes
from awgbot.bot.keyboards.bar import bar
from awgbot.bot.middleware import ADMIN
from awgbot.bot.store import open_store
from awgbot.render.overview import changes as words
from awgbot.render.updates import TG_LIMIT, release_url
from tests5.bot._agent import Agent, sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import BOT_ID, admin
from tests5.kit.tg import Tg

INSTALL = UpdateCB(action="install", tag="v5.0.1").pack()


def _plan(**kw) -> Plan:
    return Plan(**{"release": "v5.0.1", "tag": "v5.0.1", "body": "+ раз\n* два <b>", "goal": "v5.0.1", "server": "v5.0.0", "settled": True,
                   "wait": None, "expect": None, "blocked": None, "obstacles": [], **kw})


async def _parts(sockdir: str, plan: Plan, gateways: bool = False) -> screens.Parts | None:
    agent = Agent(os.path.join(sockdir, "agent.sock"))
    agent.module("updates", updates_api.Api).answer("plan", plan).answer("installed", Installed(
        version="v5.0.0", digest="", release_build=True, generation=2))
    agent.module("settings", settings_api.Api).answer("get", [Value(key="updates.repo", kind="str", text="own/fork")])
    db = open_store(Path(sockdir) / "ui")
    port = UiPort(asyncio.get_running_loop(), db=db, bot=BOT_ID, sessions=Tg)
    link = Link(port, path=agent.path, pause=(0.01, 0.05), ride=0.3)
    await agent.start()
    try:
        await link.start()
        with acting(admin().actor):
            return await changes._screen(0, link=link, gateways=gateways)
    finally:
        with contextlib.suppress(Exception):
            await link.close()
        await agent.stop()
        db.close()


async def _shown(sockdir: str, plan: Plan) -> str | None:
    parts = await _parts(sockdir, plan)
    return None if parts is None else parts[0]


@pytest.mark.parametrize("gateways", [True, False])
async def test_the_gateways_tab_comes_from_the_data_of_the_press(sockdir, gateways):
    parts = await _parts(sockdir, _plan(), gateways)
    assert parts is not None and parts[1] == bar(ADMIN, "home", gateways=gateways, at_root=False)


async def test_the_list_is_shown_with_the_way_to_update(sockdir):
    text = await _shown(sockdir, _plan())
    assert text is not None and "v5.0.0 → v5.0.1" in text and "+ раз<br>* два &lt;b&gt;" in text and INSTALL in text


async def test_a_blocked_target_says_why_and_offers_nothing(sockdir):
    text = await _shown(sockdir, _plan(blocked=Blocked(why="migration_generation", tag="v5.0.1", generation=2,
                                                       release_generation=3)))
    assert text is not None and words.MOVING in text and INSTALL not in text


async def test_without_a_target_there_is_no_screen(sockdir):
    assert await _shown(sockdir, _plan(tag="", body="")) is None


@pytest.mark.parametrize("body", ["", "строка & знак\n" * 2000])
async def test_an_empty_and_a_long_list_lead_to_the_release_page_of_the_set_repo(sockdir, body):
    text = await _shown(sockdir, _plan(body=body))
    assert text is not None and release_url("v5.0.1", "own/fork") in text and len(text) < TG_LIMIT + 200
