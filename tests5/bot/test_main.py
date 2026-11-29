"""Процесс бота (`bot/main.py`) в одном цикле событий: подставной агент на настоящем сокете, подставная сессия
Bot API, хранилище на временном каталоге.

Порядок старта: `getMe` до привета, опрос — после привета, пояса и показа профиля; агента нет — ждать с
отступом без опроса; агент перезапустился — опрос идёт, соединение вернулось, агент снова узнал бота; остановка
и SIGTERM — код 0, соединение закрыто; токен отвергнут или не по форме — бот не выходит, называет агенту
`refused` и не опрашивает; Telegram не ответил — `unreachable`, опрос всё равно; роль шлюза — диспетчер шлюза;
слова роли нет — код 1; база чужого вида — код 2, файл не тронут.

Цена ошибки: опрос до привета — нажатия без агента; бот, выходящий на отвергнутом токене, делает «не принят»
неотличимым от «не ответил»; процесс, не закрывший соединение на остановке, держит порт за мёртвым ботом.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
from pathlib import Path
from typing import Any, AsyncIterator, Callable

import pytest

from awgbot.agent.access import api as access_api
from awgbot.agent.access.model import Who
from awgbot.agent.settings import api as settings_api
from awgbot.agent.settings.model import Zone
from awgbot.agent.updates import api as updates_api
from awgbot.bot import main as bot_main
from awgbot.bot import routers
from awgbot.bot.agent import SHARES
from awgbot.bot.store import meta, open_store
from tests5.bot._agent import Agent, sockdir, until  # noqa: F401 — фикстура
from tests5.kit.tg import Reply, Tg, hang, net, ok, unauthorized

TOKEN = "4242:" + "DUMMY" * 5
ME = {"id": 4242, "is_bot": True, "first_name": "Alpha", "username": "alpha_bot"}
WHO = Who(actor="telegram:42", participant=None, roles=[], profile=None, holder=None, held=[], name="", state="none")
ZONE = Zone(name="Asia/Yekaterinburg", source="host", host="Asia/Yekaterinburg")


def noting(fact: Callable[[], None], reply: Reply) -> Reply:
    """Ответ Telegram, перед которым тест записывает, что уже случилось."""
    async def out(tg: Tg, bot: Any, method: Any) -> Any:
        fact()
        return await reply(tg, bot, method)
    return out


def _tg(me: Reply | None = None) -> Tg:
    return Tg().on("getMe", me or ok(ME)).on("deleteMyCommands", ok(True)).on("setMyCommands", ok(True)) \
        .on("getUpdates", ok([]), hang())


class Stand:
    def __init__(self, sockdir: str, tg: Tg, *, caps: tuple[str, ...] = ("server",), token: str = TOKEN) -> None:
        self.agent = Agent(os.path.join(sockdir, "agent.sock"),
                           caps=(*caps, "access", "settings", "updates"))
        self.agent.module("access", access_api.Api).answer("whoami", WHO)
        self.settings = self.agent.module("settings", settings_api.Api).answer("zone", ZONE)
        self.updates = self.agent.module("updates", updates_api.Api).answer("alive", True)
        self.tg = tg
        self.token = token
        self.store = Path(sockdir) / "ui"
        self.conf = Path(sockdir) / "conf"
        self.stop = asyncio.Event()
        self.task: asyncio.Task[int] | None = None

    def run(self, **kw: Any) -> asyncio.Task[int]:
        self.task = asyncio.ensure_future(bot_main.run(
            self.token, store=self.store, conf=self.conf, sock=self.agent.path, sessions=lambda: self.tg,
            stop=self.stop, pause=(0.01, 0.05), ride=0.3, **kw))
        return self.task

    async def code(self) -> int:
        assert self.task is not None
        return await asyncio.wait_for(self.task, 10)

    def polls(self) -> int:
        return self.tg.names().count("getUpdates")


@contextlib.asynccontextmanager
async def stand(sockdir: str, tg: Tg, **kw: Any) -> AsyncIterator[Stand]:
    s = Stand(sockdir, tg, **kw)
    await s.agent.start()
    try:
        yield s
    finally:
        s.stop.set()
        if s.task is not None:
            await asyncio.gather(s.task, return_exceptions=True)
        await s.agent.stop()


async def test_getme_before_the_welcome_and_polling_after_zone_and_profile(sockdir):
    seen: dict[str, Any] = {}
    s = Stand(sockdir, Tg())
    s.tg.on("getMe", noting(lambda: seen.setdefault("hello_at_getme", s.agent.greeter.tries), ok(ME))) \
        .on("deleteMyCommands", ok(True)).on("setMyCommands", ok(True)) \
        .on("getUpdates", noting(lambda: seen.setdefault("at_poll", (
            s.agent.greeter.tries, len(s.settings.calls_of("zone")), list(s.tg.names()))), ok([])), hang())
    await s.agent.start()
    try:
        s.run()
        await until(lambda: s.polls() >= 2)
        assert seen["hello_at_getme"] == 0, "getMe — до привета"
        tries, zones, before = seen["at_poll"]
        assert tries >= 1 and zones == 1, "опрос — после привета и пояса"
        assert "setMyCommands" in before, "опрос — после показа профиля"
        await until(lambda: len(s.agent.named) == 1)
        named = s.agent.named[0]
        assert named.ok and named.bot_id == 4242, "агент на привете получил итог getMe из памяти"
        s.stop.set()
        assert await s.code() == 0
    finally:
        s.stop.set()
        await asyncio.gather(*(t for t in [s.task] if t is not None), return_exceptions=True)
        await s.agent.stop()
    db = open_store(s.store)
    try:
        assert meta.zone(db) == ZONE.name, "пояс показа — в хранилище"
    finally:
        db.close()


async def test_without_the_agent_the_bot_waits_and_does_not_poll(sockdir, caplog):
    caplog.set_level(logging.INFO, logger="awgbot.bot")
    s = Stand(sockdir, _tg())
    try:
        s.run()
        await until(lambda: "агента нет на сокете" in caplog.text)
        assert s.polls() == 0 and not s.task.done()
        await s.agent.start()
        await until(lambda: s.polls() >= 1)
    finally:
        s.stop.set()
        await asyncio.gather(*(t for t in [s.task] if t is not None), return_exceptions=True)
        await s.agent.stop()


async def test_an_agent_restart_keeps_polling_and_the_link_comes_back(sockdir):
    async with stand(sockdir, _tg()) as s:
        s.run()
        await until(lambda: s.polls() >= 2 and len(s.agent.named) == 1)
        await s.agent.stop()
        await s.agent.start()
        await until(lambda: len(s.agent.named) == 2)
        assert s.agent.named[1].ok, "после переподключения агент снова узнал бота"
        assert not s.task.done() and s.tg.names().count("getMe") == 2, "опрос не поднимался заново"
        await until(lambda: len(s.settings.calls_of("zone")) == 2)


async def test_a_new_zone_after_reconnect_reaches_the_store(sockdir):
    other = Zone(name="Europe/Moscow", source="conf", host="UTC")
    async with stand(sockdir, _tg()) as s:
        s.settings.answer("zone", other)
        s.run()
        await until(lambda: len(s.agent.named) == 1 and s.polls() >= 1)
        await s.agent.stop()
        await s.agent.start()
        await until(lambda: len(s.settings.calls_of("zone")) == 2)
        s.stop.set()
        assert await s.code() == 0
    db = open_store(s.store)
    try:
        assert meta.zone(db) == "Europe/Moscow"
    finally:
        db.close()


async def test_stop_gives_code_0_and_closes_the_link(sockdir):
    async with stand(sockdir, _tg()) as s:
        s.run()
        await until(lambda: s.polls() >= 1 and len(s.agent.peers) == 1)
        s.stop.set()
        assert await s.code() == 0
        await until(lambda: s.agent.peers[0].closed)
        assert s.tg.closed >= 1, "сессия Bot API закрыта"


async def test_sigterm_gives_code_0(sockdir):
    async with stand(sockdir, _tg()) as s:
        s.run(signals=True)
        await until(lambda: s.polls() >= 1)
        os.kill(os.getpid(), signal.SIGTERM)
        assert await s.code() == 0
        await until(lambda: s.agent.peers[0].closed)


@pytest.mark.parametrize("token,me", [(TOKEN, unauthorized()), ("not-a-token", None)])
async def test_a_refused_token_names_refused_and_does_not_poll_nor_exit(sockdir, token, me):
    async with stand(sockdir, _tg(me), token=token) as s:
        s.run()
        await until(lambda: len(s.agent.named) == 1)
        named = s.agent.named[0]
        assert not named.ok and named.why == "refused"
        await until(lambda: len(s.settings.calls_of("zone")) == 1)
        assert s.polls() == 0 and not s.task.done(), "отвергнутый токен — без опроса, но бот на связи"
        if me is None:
            assert s.tg.sent == [], "токен не по форме — в Telegram не ходили"
        s.stop.set()
        assert await s.code() == 0


async def test_an_unreachable_telegram_names_unreachable_and_polls_anyway(sockdir):
    tg = _tg(net(connect=False))
    tg.on("getMe", ok(ME))
    async with stand(sockdir, tg) as s:
        s.run()
        await until(lambda: len(s.agent.named) == 1 and s.polls() >= 1)
        assert s.agent.named[0].why == "unreachable"
        assert "setMyCommands" not in s.tg.names(), "профиль без имени бота не показывается"


async def test_the_gateway_role_builds_the_gateway_dispatcher(sockdir, monkeypatch):
    words: list[str] = []
    real = routers.make_dispatcher

    def spy(word: str, **kw: Any) -> Any:
        words.append(word)
        return real(word, **kw)
    monkeypatch.setattr(routers, "make_dispatcher", spy)
    async with stand(sockdir, _tg(), caps=("gateway",)) as s:
        s.run()
        await until(lambda: s.polls() >= 1)
        assert words == ["gateway"]


async def test_without_a_role_word_the_code_is_1(sockdir):
    async with stand(sockdir, _tg(), caps=()) as s:
        s.run()
        assert await s.code() == 1
        assert s.polls() == 0


async def test_a_foreign_store_gives_code_2_and_is_not_touched(sockdir):
    async with stand(sockdir, _tg()) as s:
        s.store.mkdir(mode=0o700)
        foreign = s.store / "ui.db"
        foreign.write_bytes(b"not a database at all" * 8)
        s.run()
        assert await s.code() == 2
        assert foreign.read_bytes() == b"not a database at all" * 8
        assert s.tg.sent == [] and s.agent.greeter.tries == 0, "до хранилища — ни Telegram, ни агента"


def test_threads_cover_the_agent_share_the_event_wait_the_store_and_the_port():
    assert bot_main.THREADS >= bot_main.AGENT_CALLS + 2 + SHARES["agent"]
    assert bot_main.THREADS > 5, "стандартный исполнитель на одном ядре — пять нитей"
