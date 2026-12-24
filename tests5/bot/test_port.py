"""Порт интерфейса у бота (`bot/api.py`): кто бот — из памяти, проба чужого токена — `getMe` временной сессией
с потолком ниже класса чтения у заглушки агента; токен не принят — `failed{why: token}`, Telegram не ответил —
`None`; токен — ни в журнале, ни в данных отказа.

Цена ошибки: ответ пробы позже 5 с — агент видит свой `timeout` и не отличает «не принят» от «не ответил»;
токен в журнале или отказе — секрет бота в файлах и в выводе терминала.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time

import pytest

from awgbot.agent.channels.telegram.model import AdapterInfo, BotIdentity, UiLoaded
from awgbot.bot import api as bot_api
from awgbot.bot.agent import Link
from awgbot.bot.api import GETME_S, UNNAMED, UiPort, ask
from awgbot.bot.place import Place
from awgbot.bot.store import KIND, nav, open_store, part
from awgbot.proto.fdio import fd_of, read_fd as read
from awgbot.common import timeouts
from awgbot.proto.errors import ApiError, RemoteError
from tests5.bot._agent import Agent, sockdir, until  # noqa: F401 — фикстура
from tests5.kit.tg import ME, Tg, hang, net, not_found, ok, unauthorized

TOKEN = "4242:" + "DUMMY" * 5
INFO = AdapterInfo(provider="telegram", bot_id=4242, username="alpha_bot", name="Alpha", ok=True)
UNREACHABLE = AdapterInfo(provider="telegram", bot_id=None, username="", name="", ok=False, why="unreachable")
_stores: list = []


@pytest.fixture(autouse=True)
def _store(tmp_path):
    db = open_store(tmp_path / "ui")
    _stores.append(db)
    yield
    _stores.remove(db)
    db.close()


def _port(tg: Tg, bot: int | None = 4242) -> UiPort:
    return UiPort(asyncio.get_running_loop(), db=_stores[-1], bot=bot, sessions=lambda: tg)


async def test_identity_is_the_memory_and_starts_as_unnamed():
    port = _port(Tg())
    first = await asyncio.to_thread(port.identity)
    assert (first.ok, first.why, first.bot_id) == (False, "unreachable", None)
    info = AdapterInfo(provider="telegram", bot_id=4242, username="alpha_bot", name="Alpha", ok=True)
    port.named(info)
    assert await asyncio.to_thread(port.identity) == info


async def test_an_accepted_token_names_the_bot_and_closes_the_session():
    tg = Tg().on("getMe", ok(ME))
    got = await asyncio.to_thread(_port(tg).getme, TOKEN)
    assert got == BotIdentity(id=4242, username="alpha_bot", name="Alpha")
    assert tg.names() == ["getMe"] and tg.closed == 1


@pytest.mark.parametrize("reply", [unauthorized(), not_found()])
async def test_a_refused_token_is_failed_token(reply):
    tg = Tg().on("getMe", reply)
    with pytest.raises(ApiError) as out:
        await asyncio.to_thread(_port(tg).getme, TOKEN)
    assert (out.value.name, out.value.data) == ("failed", {"why": "token"})
    assert tg.closed == 1


@pytest.mark.parametrize("connect", [True, False])
async def test_a_network_failure_is_none(connect):
    tg = Tg().on("getMe", net(connect=connect))
    assert await asyncio.to_thread(_port(tg).getme, TOKEN) is None
    assert tg.closed == 1


async def test_a_token_of_a_wrong_shape_is_failed_token_shape():
    tg = Tg()
    with pytest.raises(ApiError) as out:
        await asyncio.to_thread(_port(tg).getme, "DUMMY")
    assert out.value.data == {"why": "token", "check": "shape"}
    assert tg.sent == []


async def test_an_answer_slower_than_the_ceiling_is_none_before_the_read_class_runs_out():
    assert GETME_S < timeouts.LOCAL_READ
    tg = Tg().on("getMe", hang())
    began = time.monotonic()
    assert await asyncio.to_thread(_port(tg).getme, TOKEN) is None
    assert time.monotonic() - began < timeouts.LOCAL_READ
    await until(lambda: tg.closed == 1)


async def test_the_agent_gets_the_refusal_over_the_wire_without_the_token(sockdir, caplog):
    caplog.set_level(logging.DEBUG)
    agent, tg = Agent(os.path.join(sockdir, "agent.sock")), Tg().on("getMe", unauthorized(), net(connect=False))
    await agent.start()
    link = Link(_port(tg), path=os.path.join(sockdir, "agent.sock"), pause=(0.01, 0.05))
    try:
        await link.start()
        await until(lambda: bool(agent.peers))
        with pytest.raises(RemoteError) as out:
            await asyncio.to_thread(agent.ui().getme, TOKEN)
        assert (out.value.name, out.value.data.get("why")) == ("failed", "token")
        assert await asyncio.to_thread(agent.ui().getme, TOKEN) is None
        assert TOKEN not in repr(out.value.data)
        assert TOKEN not in caplog.text and TOKEN.split(":")[1] not in caplog.text
    finally:
        await link.close()
        await agent.stop()


@pytest.mark.parametrize("reply, why", [(unauthorized(), "refused"), (not_found(), "refused"),
                                        (net(connect=True), "unreachable"), (net(connect=False), "unreachable")])
async def test_the_own_getme_names_why_it_failed(reply, why, caplog):
    from aiogram import Bot
    caplog.set_level(logging.DEBUG)
    info = await ask(Bot(TOKEN, session=Tg().on("getMe", reply)))
    assert (info.ok, info.why, info.bot_id) == (False, why, None)
    assert TOKEN not in caplog.text


async def test_the_own_getme_accepted():
    from aiogram import Bot
    info = await ask(Bot(TOKEN, session=Tg().on("getMe", ok(ME))))
    assert info == AdapterInfo(provider="telegram", bot_id=4242, username="alpha_bot", name="Alpha", ok=True)


def test_the_port_serves_the_whole_ui_port():
    assert bot_api.SERVED == frozenset({"identity", "getme", "ui_export", "ui_import"})


async def test_the_agent_takes_and_gives_the_ui_part_over_the_wire(sockdir, tmp_path):
    agent = Agent(os.path.join(sockdir, "agent.sock"))
    await agent.start()
    port = _port(Tg())
    port.named(INFO)
    nav.touch(_stores[-1], Place(77), 12)
    link = Link(port, path=os.path.join(sockdir, "agent.sock"), pause=(0.01, 0.05))
    try:
        await link.start()
        await until(lambda: bool(agent.peers))
        began = time.monotonic()
        fd = await asyncio.to_thread(agent.ui().ui_export)
        assert time.monotonic() - began < timeouts.LOCAL_READ
        try:
            data = read(fd)
        finally:
            os.close(fd)
        assert json.loads(data)["kind"] == KIND and json.loads(data)["bot"] == 4242
        other = open_store(tmp_path / "other")
        try:
            assert part.load(other, data, 4242) == UiLoaded(why="")
            nav.touch(other, Place(77), 50)
            moved = part.export(other, 4242)
        finally:
            other.close()
        for payload, why in ((moved, ""), (b"not a part", "format")):
            given = fd_of(payload)
            try:
                assert await asyncio.to_thread(agent.ui().ui_import, given) == UiLoaded(why=why)
            finally:
                os.close(given)
        assert nav.live(_stores[-1], Place(77)) == 50
    finally:
        await link.close()
        await agent.stop()


async def test_a_part_not_in_form_is_refused_and_the_given_descriptor_is_closed():
    port = _port(Tg())
    given = fd_of(b"{}")
    got = await asyncio.to_thread(port.ui_import, given)
    assert got.why == "format"
    with pytest.raises(OSError):
        os.fstat(given)


async def test_a_telegram_silent_since_the_start_does_not_make_the_own_part_foreign(tmp_path):
    port = _port(Tg())
    port.named(UNREACHABLE)                                      # `getMe` на старте не прошёл: номера из него нет
    nav.touch(_stores[-1], Place(77), 12)
    fd = await asyncio.to_thread(port.ui_export)
    try:
        data = read(fd)
    finally:
        os.close(fd)
    assert json.loads(data)["bot"] == 4242
    other = open_store(tmp_path / "other")
    try:
        nav.touch(other, Place(77), 50)
        given = fd_of(part.export(other, 4242))
    finally:
        other.close()
    assert await asyncio.to_thread(port.ui_import, given) == UiLoaded(why="")
    assert nav.live(_stores[-1], Place(77)) == 50
    with pytest.raises(OSError):
        os.fstat(given)


async def test_without_the_own_number_both_part_operations_are_unavailable():
    port = _port(Tg(), bot=None)
    port.named(INFO)                                             # и `getMe` не подменяет номер из токена
    nav.touch(_stores[-1], Place(77), 12)
    with pytest.raises(ApiError) as out:
        await asyncio.to_thread(port.ui_export)
    assert (out.value.name, out.value.data) == ("unavailable", {"why": UNNAMED})
    given = fd_of(part.export(_stores[-1], 4242))
    with pytest.raises(ApiError) as out:
        await asyncio.to_thread(port.ui_import, given)
    assert (out.value.name, out.value.data) == ("unavailable", {"why": UNNAMED})
    with pytest.raises(OSError):
        os.fstat(given)
