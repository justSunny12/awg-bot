"""Провод бота к агенту (`bot/agent.py`) против подставного агента на настоящем сокете: привет и роль по
возможностям привета, порт интерфейса на том же соединении (ответ из памяти, часть порта не исполняется),
переподключение после перезапуска агента и пережидание вызовов в его окне, отказ `version` на привете,
актор из контекста, ключи действий обновления и их повтор, пачка чтений.

Цена ошибки: бот, который не переподключился, оставляет агента без исполнителя порта; два действия одного
нажатия под одним ключом — второе отвергнуто как конфликт; ключ, разный у повтора доставки, — действие
исполнено дважды; действие в пачке — без ключа.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import time
from typing import Any

import pytest

from awgbot.agent.access import api as access_api
from awgbot.agent.access.model import Who
from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.identity import api as identity_api
from awgbot.agent.settings import api as settings_api
from awgbot.agent.settings.model import Zone
from awgbot.agent.updates import api as updates_api
from awgbot.bot.agent import SELF, Link, acting, pressed, written
from awgbot.bot.api import UiPort
from awgbot.bot.store import KIND, open_store
from awgbot.proto.fdio import read_fd as read
from awgbot.common import timeouts
from awgbot.proto.client import options
from awgbot.proto.errors import RemoteError
from tests5.bot._agent import Agent, sockdir, until  # noqa: F401 — фикстура
from tests5.kit.tg import Tg

INFO = AdapterInfo(provider="telegram", bot_id=4242, username="alpha_bot", name="Alpha", ok=True)
WHO = Who(actor="telegram:42", participant=None, roles=[], profile=None, holder=None, held=[], name="", state="none")
ZONE = Zone(name="UTC", source="host", host="UTC")
RIDE = 0.3                       # окно пережидания вызовов в тестах — короче настоящего


def _path(sockdir: str) -> str:
    return os.path.join(sockdir, "agent.sock")


def _agent(sockdir: str, caps: tuple[str, ...] = ("server", "access")) -> Agent:
    agent = Agent(_path(sockdir), caps=caps)
    agent.module("access", access_api.Api).answer("whoami", WHO)
    return agent


def _link(sockdir: str, tg: Tg | None = None, *, ride: float = timeouts.LOCAL_RIDE) -> Link:
    port = UiPort(asyncio.get_running_loop(), db=open_store(Path(sockdir) / "ui"), bot=INFO.bot_id,
                sessions=lambda: tg if tg is not None else Tg())
    port.named(INFO)
    return Link(port, path=_path(sockdir), pause=(0.01, 0.05), ride=ride)


# ── привет, роль, порт ───────────────────────────────────────────────────────

@pytest.mark.parametrize("role", ["server"])
async def test_the_role_is_the_role_word_of_the_welcome(sockdir, role):
    agent = _agent(sockdir, caps=("access", role))
    await agent.start()
    link = _link(sockdir)
    try:
        assert await link.start() == role and link.role == role
    finally:
        await link.close()
        await agent.stop()


async def test_without_a_role_word_the_bot_exits_with_code_1(sockdir):
    agent = _agent(sockdir, caps=("access", "slots"))
    await agent.start()
    link = _link(sockdir)
    try:
        with pytest.raises(SystemExit) as out:
            await link.start()
        assert out.value.code == 1
        assert link.held() is None
    finally:
        await link.close()
        await agent.stop()


async def test_the_agent_asks_who_the_bot_is_and_gets_the_memory_without_the_network(sockdir):
    agent, tg = _agent(sockdir), Tg()
    await agent.start()
    link = _link(sockdir, tg)
    try:
        await link.start()
        await until(lambda: len(agent.named) == 1)
        assert agent.named == [INFO]
        assert tg.sent == [], "ответ на identity ходил в Telegram"
    finally:
        await link.close()
        await agent.stop()


async def test_the_ui_part_of_the_port_is_served(sockdir):
    agent = _agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        await until(lambda: bool(agent.peers))
        fd = await asyncio.to_thread(agent.ui().ui_export)
        try:
            assert json.loads(read(fd))["kind"] == KIND
        finally:
            os.close(fd)
    finally:
        await link.close()
        await agent.stop()


async def test_after_the_agent_restarts_the_bot_reconnects_and_names_itself_again(sockdir):
    agent = _agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        await until(lambda: len(agent.named) == 1)
        await agent.stop()
        await until(lambda: link.held() is None)
        await agent.start()
        await until(lambda: len(agent.named) == 2)
        assert agent.named == [INFO, INFO]
        with acting(SELF):
            assert await link.of(access_api.Api, "access").whoami() == WHO
        assert link.role == "server"
    finally:
        await link.close()
        await agent.stop()


async def test_a_call_in_the_restart_window_waits_and_passes(sockdir):
    agent = _agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        await agent.stop()
        await until(lambda: link.held() is None)
        with acting(SELF):
            call = asyncio.ensure_future(link.of(access_api.Api, "access").whoami())
        await asyncio.sleep(0.05)
        assert not call.done()
        await agent.start()
        assert await call == WHO
    finally:
        await link.close()
        await agent.stop()


async def test_a_call_longer_than_the_ride_is_refused_as_absent(sockdir):
    agent = _agent(sockdir)
    await agent.start()
    link = _link(sockdir, ride=RIDE)
    try:
        await link.start()
        began = time.monotonic()                                 # окно — от разрыва, он не раньше этой отметки
        await agent.stop()
        await until(lambda: link.held() is None)
        with acting(SELF), options(dl=60_000), pytest.raises(RemoteError) as out:
            await link.of(access_api.Api, "access").whoami()
        spent = time.monotonic() - began
        assert (out.value.name, out.value.data.get("why")) == ("unavailable", "absent")
        assert spent < 60, "вызов ждал свой срок, а не окно перезапуска"
        assert spent >= RIDE, "отказ раньше окна перезапуска"
    finally:
        await link.close()


async def test_a_version_refusal_is_retried_with_one_log_line_per_value(sockdir, caplog):
    caplog.set_level(logging.WARNING, logger="awgbot.bot.agent")
    agent = _agent(sockdir)
    agent.greeter.refuse_v = "9.9.1"
    await agent.start()
    link = _link(sockdir)
    try:
        started = asyncio.ensure_future(link.start())
        await until(lambda: agent.greeter.tries >= 3)
        agent.greeter.refuse_v = "9.9.2"
        tries = agent.greeter.tries
        await until(lambda: agent.greeter.tries >= tries + 3)
        assert not started.done()
        agent.greeter.refuse_v = None
        assert await started == "server"
        lines = [r.getMessage() for r in caplog.records]
        assert sum("9.9.1" in line for line in lines) == 1
        assert sum("9.9.2" in line for line in lines) == 1
    finally:
        await link.close()
        await agent.stop()


# ── актор и ключи ────────────────────────────────────────────────────────────

async def test_each_call_carries_the_actor_set_by_the_context(sockdir):
    agent = _agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        access = link.of(access_api.Api, "access")
        with acting(SELF):
            await access.whoami()
        with acting("telegram:42"):
            await access.whoami()
            with acting("adapter:telegram"):
                await access.whoami()
            await access.whoami()
        assert [a for op, a in agent.actors if op == "access.whoami"] == \
            ["adapter:telegram", "telegram:42", "adapter:telegram", "telegram:42"]
        for wrong in ("cli:root", "telegram:", "42", "telegram:abc", "adapter:cli"):
            with pytest.raises(ValueError):
                with acting(wrong):
                    pass
    finally:
        await link.close()
        await agent.stop()


def _keyed_agent(sockdir: str) -> tuple[Agent, Any, Any]:
    agent = _agent(sockdir)
    names = agent.module("identity", identity_api.Api).answer("label_refresh", True).answer("label_refresh", False)
    names.answer("seen", True)
    alive = agent.module("updates", updates_api.Api).answer("alive", True)
    return agent, names, alive


async def _two_actions(link: Link, update: str) -> list[bool]:
    identity, updates = link.of(identity_api.Api, "identity"), link.of(updates_api.Api, "updates")
    with acting("telegram:42", update):
        first = await identity.label_refresh("telegram", "42", "Ann", "ann")
        await identity.seen("telegram", "42", "Ann", "ann", "telegram:4242")
        await updates.alive("telegram")
        second = await identity.label_refresh("telegram", "42", "Bob", "bob")
    return [first, second]


async def test_two_actions_of_one_update_get_two_keys_and_a_repeat_gets_the_same_keys_and_outcomes(sockdir):
    agent, names, _ = _keyed_agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        assert await _two_actions(link, pressed("777")) == [True, False]
        assert agent.keys == ["telegram:42|cb:777:1", "telegram:42|cb:777:2"], "seen и alive — без ключа и без номера"
        assert await _two_actions(link, pressed("777")) == [True, False], "повтор доставки получил не прежние исходы"
        assert agent.keys[2:] == agent.keys[:2]
        assert len(names.calls_of("label_refresh")) == 2, "повтор исполнил действие второй раз"
        assert len(names.calls_of("seen")) == 2
        await _two_actions(link, written(4242, 88, 9))
        assert agent.keys[4:] == ["telegram:42|msg:4242:88:9:1", "telegram:42|msg:4242:88:9:2"]
    finally:
        await link.close()
        await agent.stop()


async def test_an_action_outside_an_update_has_no_key(sockdir):
    agent, names, _ = _keyed_agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        with acting(SELF):
            await link.of(identity_api.Api, "identity").label_refresh("telegram", "42", "Ann", "ann")
        with acting("adapter:telegram"):
            await link.of(identity_api.Api, "identity").label_refresh("telegram", "42", "Ann", "ann")
        assert agent.keys == [] and len(names.calls_of("label_refresh")) == 2
        assert [a for op, a in agent.actors if op == "identity.label_refresh"] == ["adapter:telegram"] * 2
    finally:
        await link.close()
        await agent.stop()


async def test_an_action_of_a_person_outside_an_update_is_refused_before_the_wire(sockdir):
    agent, names, alive = _keyed_agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        identity, updates = link.of(identity_api.Api, "identity"), link.of(updates_api.Api, "updates")
        with acting("telegram:42"):
            with pytest.raises(ValueError):
                await identity.label_refresh("telegram", "42", "Ann", "ann")
            assert names.calls_of("label_refresh") == [] and agent.actors == [], "действие ушло по проводу"
            await link.of(access_api.Api, "access").whoami()                   # чтение — от любого актора
            await identity.seen("telegram", "42", "Ann", "ann", "telegram:4242")   # без ключа по договору
            await updates.alive("telegram")
        with acting(SELF):
            await identity.label_refresh("telegram", "42", "Ann", "ann")
        with acting("telegram:42", pressed("9")):
            await identity.label_refresh("telegram", "42", "Ann", "ann")
        assert [op for op, _ in agent.actors] == \
            ["access.whoami", "identity.seen", "updates.alive", "identity.label_refresh", "identity.label_refresh"]
        assert agent.keys == ["telegram:42|cb:9:1"]
        assert len(names.calls_of("label_refresh")) == 2
    finally:
        await link.close()
        await agent.stop()


async def test_a_task_spawned_in_an_update_cannot_act_for_the_person_after_the_update_ends(sockdir):
    agent, names, _ = _keyed_agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        identity = link.of(identity_api.Api, "identity")
        ended = asyncio.Event()

        async def late() -> None:
            await ended.wait()
            await identity.label_refresh("telegram", "42", "Bob", "bob")

        with acting("telegram:42", pressed("9")):
            spawned = asyncio.create_task(late())
            assert await identity.label_refresh("telegram", "42", "Ann", "ann") is True
        ended.set()
        with pytest.raises(ValueError):
            await spawned
        assert agent.keys == ["telegram:42|cb:9:1"], "после конца обновления ушло действие под его ключом"
        assert [op for op, _ in agent.actors] == ["identity.label_refresh"]
        assert len(names.calls_of("label_refresh")) == 1
    finally:
        await link.close()
        await agent.stop()


async def test_an_action_without_an_actor_is_refused_before_the_wire(sockdir):
    agent, names, _ = _keyed_agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        with pytest.raises(ValueError):
            await link.of(identity_api.Api, "identity").label_refresh("telegram", "42", "Ann", "ann")
        assert agent.actors == [] and names.calls_of("label_refresh") == []
    finally:
        await link.close()
        await agent.stop()


# ── пачка ────────────────────────────────────────────────────────────────────

async def test_a_batch_is_one_line_with_answers_in_order_and_a_refusal_in_its_place(sockdir):
    agent = _agent(sockdir)
    agent.module("settings", settings_api.Api).answer("zone", ZONE)
    agent.module("identity", identity_api.Api).refuse("stale", "denied", {"why": "role"})
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        access, settings = link.of(access_api.Api, "access"), link.of(settings_api.Api, "settings")
        identity = link.of(identity_api.Api, "identity")
        with acting("telegram:42"):
            got = await link.batch(access.whoami.call(), identity.stale.call("telegram", "2026-11-05T14:05:00+03:00"), settings.zone.call())
        assert agent.batches == [3]
        assert got[0] == WHO and got[2] == ZONE
        assert isinstance(got[1], RemoteError) and got[1].name == "denied"
        assert {a for op, a in agent.actors} == {"telegram:42"}
    finally:
        await link.close()
        await agent.stop()


async def test_a_batch_takes_no_action(sockdir):
    agent, _, _ = _keyed_agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        identity = link.of(identity_api.Api, "identity")
        with pytest.raises(ValueError):
            await link.batch(identity.stale.call("telegram", "2026-11-05T14:05:00+03:00"),
                             identity.label_refresh.call("telegram", "42", "Ann", "ann"))
        assert agent.batches == [] and agent.actors == []
    finally:
        await link.close()
        await agent.stop()
