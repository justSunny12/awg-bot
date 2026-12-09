"""Провод бота к агенту (`bot/agent.py`): актор только явный и только своей формы, одно правило ожидания
соединения у вызова и у пачки, повтор неотправленного тем же ключом, отмена на привете, закрытие, сбой задачи
соединения и смена роли у переподключения, ключи сообщений с номером бота, набор операций порта.

Цена ошибки: вызов без актора с правами цикла бота — действие человека без его прав; после долгого отсутствия
агента вызовы отказывают и при живой связи; пачка в окне переподключения держит экран дольше класса чтения;
повтор записанного запроса — действие дважды; соединение, брошенное отменой на привете, — висящая задача и
второй исполнитель порта; сбой задачи соединения без выхода — бот глух до ручного перезапуска.
"""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any

import pytest

from awgbot.agent.access import api as access_api
from awgbot.agent.access.model import Who
from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.identity import api as identity_api
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.bot import agent as bot_agent
from awgbot.bot import api as bot_api
from awgbot.bot.agent import SELF, SERVED, Link, acting, pressed, written
from awgbot.bot.api import UiPort
from awgbot.bot.store import open_store
from awgbot.common import timeouts
from awgbot.proto.errors import RemoteError
from tests5.bot._agent import LIMIT_S, Agent, sockdir, until  # noqa: F401 — фикстура
from tests5.kit.tg import Tg

INFO = AdapterInfo(provider="telegram", bot_id=4242, username="alpha_bot", name="Alpha", ok=True)
WHO = Who(actor="telegram:42", participant=None, roles=[], profile=None, holder=None, held=[], name="", state="none")
RIDE = 0.2
PAUSE = (0.01, 0.05)


def _path(sockdir: str) -> str:
    return os.path.join(sockdir, "agent.sock")


def _agent(sockdir: str, caps: tuple[str, ...] = ("server", "access")) -> tuple[Agent, Any]:
    agent = Agent(_path(sockdir), caps=caps)
    return agent, agent.module("access", access_api.Api).answer("whoami", WHO)


def _link(sockdir: str, *, ride: float = timeouts.LOCAL_RIDE) -> Link:
    port = UiPort(asyncio.get_running_loop(), db=open_store(Path(sockdir) / "ui"), bot=INFO.bot_id, sessions=Tg)
    port.named(INFO)
    return Link(port, path=_path(sockdir), pause=PAUSE, ride=ride)


async def _whoami(link: Link) -> Any:
    with acting(SELF):
        return await link.of(access_api.Api, "access").whoami()


# ── актор ────────────────────────────────────────────────────────────────────

async def test_a_call_outside_acting_goes_without_an_actor_and_is_denied(sockdir):
    agent, access = _agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        with pytest.raises(RemoteError) as out:
            await link.of(access_api.Api, "access").whoami()
        assert (out.value.name, out.value.data.get("why")) == ("denied", "actor")
        [got] = await link.batch(link.of(access_api.Api, "access").whoami.call())
        assert isinstance(got, RemoteError) and (got.name, got.data.get("why")) == ("denied", "actor")
        assert access.calls_of("whoami") == [], "вызов без актора исполнен"
        assert all(actor != SELF for _, actor in agent.actors), "вызов без актора получил права цикла бота"
    finally:
        await link.close()
        await agent.stop()


@pytest.mark.parametrize("wrong", ["telegram:abc", "adapter:cli", "adapter:", "cli:root", "system:bot",
                                   "telegram:0", "telegram:42 ", ""])
def test_acting_takes_only_a_person_or_the_own_adapter(wrong):
    with pytest.raises(ValueError):
        with acting(wrong):
            pass


@pytest.mark.parametrize("right", [SELF, "telegram:42", "telegram:9223372036854775807"])
def test_acting_accepts_a_person_and_the_own_adapter(right):
    with acting(right):
        pass


# ── ожидание соединения ──────────────────────────────────────────────────────

async def test_after_an_absence_longer_than_the_ride_the_first_call_after_the_return_passes(sockdir):
    agent, _ = _agent(sockdir)
    await agent.start()
    link = _link(sockdir, ride=RIDE)
    try:
        await link.start()
        await agent.stop()
        await until(lambda: link.held() is None)
        began = time.monotonic()
        while time.monotonic() - began <= RIDE + PAUSE[1]:       # отсутствие дольше окна и последнего отступа
            with pytest.raises(RemoteError) as out:
                await _whoami(link)
            assert out.value.data.get("why") == "absent"
        await agent.start()
        await until(lambda: link.held() is not None)
        assert await _whoami(link) == WHO
    finally:
        await link.close()
        await agent.stop()


async def test_after_a_break_older_than_the_ride_a_call_and_a_batch_are_refused_at_once(sockdir):
    agent, access = _agent(sockdir)
    await agent.start()
    link = _link(sockdir, ride=RIDE)
    try:
        await link.start()
        await agent.stop()
        await until(lambda: link.held() is None)
        with pytest.raises(RemoteError):                         # дожидается конца окна от разрыва
            await _whoami(link)
        began = time.monotonic()
        with pytest.raises(RemoteError) as out:
            await _whoami(link)
        assert (out.value.name, out.value.data.get("why")) == ("unavailable", "absent")
        with acting(SELF), pytest.raises(RemoteError) as out:
            await link.batch(link.of(access_api.Api, "access").whoami.call())
        assert (out.value.name, out.value.data.get("why")) == ("unavailable", "absent")
        assert time.monotonic() - began < RIDE / 4, "вызов после окна от разрыва ждал своё окно"
    finally:
        await link.close()
        await agent.stop()


@pytest.mark.parametrize("back", [True, False])
async def test_a_call_begun_inside_the_window_waits_only_up_to_the_break_plus_the_ride(sockdir, back):
    ride = 1.0
    agent, _ = _agent(sockdir)
    await agent.start()
    link = _link(sockdir, ride=ride)
    try:
        await link.start()
        before = time.monotonic()                                # разрыв — не раньше этой отметки
        await agent.stop()
        await until(lambda: link.held() is None)
        await asyncio.sleep(ride / 2)
        began = time.monotonic()
        call = asyncio.ensure_future(_whoami(link))
        if back:
            await agent.start()
            assert await call == WHO
            assert time.monotonic() - before < ride
            return
        with pytest.raises(RemoteError) as out:
            await call
        ended = time.monotonic()
        assert out.value.data.get("why") == "absent"
        assert ended - before >= ride, "отказ раньше конца окна от разрыва"
        assert ended - began < ride * 0.9, "вызов ждал окно от своего начала, а не от разрыва"
    finally:
        await link.close()
        await agent.stop()


async def test_a_batch_in_the_reconnect_window_takes_the_rest_of_its_term(sockdir):
    agent, _ = _agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        await agent.stop()
        await until(lambda: link.held() is None)
        with acting(SELF):
            began = time.monotonic()
            batch = asyncio.ensure_future(link.batch(link.of(access_api.Api, "access").whoami.call()))
            await asyncio.sleep(0.05)
            await agent.start()
            assert await batch == [WHO]
            spent = time.monotonic() - began
        dl = agent.batch_dls[-1]
        assert dl is not None and dl < timeouts.CLASS_MS["read"], "пачка после ожидания взяла срок целиком"
        assert dl / 1000 + spent <= timeouts.CLASS_MS["read"] / 1000 + 0.5
    finally:
        await link.close()
        await agent.stop()


async def test_a_batch_refuses_a_wait_read_before_sending(sockdir):
    agent, _ = _agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        events = link.of(eventq_api.Api, "eventq")
        with acting(SELF), pytest.raises(ValueError):
            await link.batch(link.of(access_api.Api, "access").whoami.call(), events.wait.call("telegram"))
        assert agent.batches == []
    finally:
        await link.close()
        await agent.stop()


# ── повтор неотправленного ───────────────────────────────────────────────────

def _break_once(link: Link, attr: str, why: str) -> list[int]:
    """Первый вызов `attr` текущего соединения: соединение рвётся, отказ `unavailable{why}` — как у записи,
    которая не удалась."""
    peer = link._peer                                            # noqa: SLF001 — подмена одного соединения
    assert peer is not None
    hit: list[int] = []

    async def broken(*args: Any, **kwargs: Any) -> Any:
        hit.append(1)
        peer.shut()
        raise RemoteError("unavailable", {"why": why}, via="agent")

    setattr(peer, attr, broken)
    return hit


async def test_an_unsent_action_is_repeated_by_a_new_connection_under_the_same_key(sockdir):
    agent, _ = _agent(sockdir)
    names = agent.module("identity", identity_api.Api).answer("label_refresh", True)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        await until(lambda: len(agent.peers) == 1)
        hit = _break_once(link, "call", "write")
        with acting("telegram:42", pressed("777")):
            assert await link.of(identity_api.Api, "identity").label_refresh("telegram", "42", "Ann", "ann") is True
        assert hit == [1] and len(agent.peers) == 2, "повтор ушёл не новым соединением"
        assert agent.keys == ["telegram:42|cb:777:1"] and len(names.calls_of("label_refresh")) == 1
    finally:
        await link.close()
        await agent.stop()


async def test_an_unsent_batch_is_repeated_by_a_new_connection(sockdir):
    agent, _ = _agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        hit = _break_once(link, "call_batch", "write")
        with acting(SELF):
            assert await link.batch(link.of(access_api.Api, "access").whoami.call()) == [WHO]
        assert hit == [1] and agent.batches == [1]
    finally:
        await link.close()
        await agent.stop()


async def test_a_closed_connection_after_sending_is_not_repeated(sockdir):
    agent, access = _agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        hit = _break_once(link, "call", "closed")
        with pytest.raises(RemoteError) as out:
            await _whoami(link)
        assert (out.value.name, out.value.data.get("why")) == ("unavailable", "closed") and hit == [1]
    finally:
        await link.close()
        await agent.stop()


# ── жизнь соединения ─────────────────────────────────────────────────────────

async def test_a_cancel_on_the_hello_leaves_no_connection_and_no_task(sockdir, monkeypatch):
    agent, _ = _agent(sockdir)
    agent.greeter.stall = threading.Event()
    opened: list[Any] = []
    real = bot_agent.connect_unix

    async def watched(*args: Any, **kwargs: Any) -> Any:
        got = await real(*args, **kwargs)
        opened.append(got)
        return got

    monkeypatch.setattr(bot_agent, "connect_unix", watched)
    await agent.start()
    link = _link(sockdir)
    try:
        started = asyncio.ensure_future(link.start())
        await until(lambda: agent.greeter.tries >= 1)
        started.cancel()
        with pytest.raises(asyncio.CancelledError):
            await started
        assert len(opened) == 1
        peer, task = opened[0]
        assert peer.closed and task.done(), "отмена на привете оставила соединение или задачу чтения"
        assert link.held() is None
    finally:
        agent.greeter.stall.set()
        await link.close()
        await agent.stop()


async def test_after_close_a_call_is_refused_at_once(sockdir):
    agent, _ = _agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        await agent.stop()
        await until(lambda: link.held() is None)
        waiting = asyncio.ensure_future(_whoami(link))           # ждёт возврата агента в окне `LOCAL_RIDE`
        await asyncio.sleep(0.05)
        began = time.monotonic()
        await link.close()
        with pytest.raises(RemoteError) as out:
            await waiting
        assert (out.value.name, out.value.data.get("why")) == ("unavailable", "closing")
        with pytest.raises(RemoteError) as out:
            await _whoami(link)
        assert out.value.data.get("why") == "closing"
        assert time.monotonic() - began < timeouts.LOCAL_RIDE / 2, "после закрытия вызов ждал окно"
    finally:
        await link.close()


async def test_a_failure_of_the_connection_task_ends_the_process_with_code_1(sockdir, caplog):
    caplog.set_level(logging.ERROR, logger="awgbot.bot.agent")
    agent, _ = _agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()

        async def boom() -> str | None:
            raise RuntimeError("DUMMY")

        link._connect = boom                                     # type: ignore[method-assign] # noqa: SLF001
        await agent.stop()
        assert await asyncio.wait_for(link.ended(), LIMIT_S) == 1
        assert [r for r in caplog.records if r.name == "awgbot.bot.agent" and r.levelno >= logging.ERROR]
    finally:
        await link.close()


async def test_a_changed_role_at_reconnect_ends_the_process_with_code_1(sockdir):
    agent, _ = _agent(sockdir)
    await agent.start()
    link = _link(sockdir)
    other, _ = _agent(sockdir, caps=("gateway", "access"))
    try:
        assert await link.start() == "server"
        await agent.stop()
        await other.start()
        assert await asyncio.wait_for(link.ended(), LIMIT_S) == 1
        assert link.role == "server"
    finally:
        await link.close()
        await other.stop()


# ── ключи, заглушки, порт ────────────────────────────────────────────────────

async def test_message_keys_differ_between_bots(sockdir):
    agent, _ = _agent(sockdir)
    agent.module("identity", identity_api.Api).answer("label_refresh", True)
    await agent.start()
    link = _link(sockdir)
    try:
        await link.start()
        for bot in (4242, 4243):
            with acting("telegram:42", written(bot, 88, 9)):
                await link.of(identity_api.Api, "identity").label_refresh("telegram", "42", "Ann", "ann")
        assert agent.keys == ["telegram:42|msg:4242:88:9:1", "telegram:42|msg:4243:88:9:1"]
    finally:
        await link.close()
        await agent.stop()


def test_the_longest_message_key_fits_the_frame():
    longest = written(2**63 - 1, -(2**63), 2**63 - 1) + ":999"
    assert len(longest) <= 128 and longest.isascii() and " " not in longest
    assert len(pressed("9" * 64) + ":999") <= 128


async def test_a_stub_is_built_once_per_contract(sockdir):
    link = _link(sockdir)
    assert link.of(access_api.Api, "access") is link.of(access_api.Api, "access")
    assert link.of(access_api.Api, "access") is not link.of(identity_api.Api, "identity")


async def test_the_registered_port_ops_are_the_served_ones(sockdir):
    link = _link(sockdir)
    own = link._own.ops                                          # noqa: SLF001 — что зарегистрировано на проводе
    assert {name.removeprefix(f"{bot_agent.PORT}.") for name in own} == SERVED
    assert bot_api.SERVED is SERVED
