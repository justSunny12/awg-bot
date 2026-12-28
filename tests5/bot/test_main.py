"""Процесс бота (`bot/main.py`) в одном цикле событий: подставной агент на настоящем сокете, подставная сессия
Bot API, хранилище на временном каталоге.

Порядок старта: `getMe` до привета, опрос — после привета и пояса, показ профиля — после опроса; агента нет — ждать с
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
import json
import logging
import os
import signal
import sqlite3
import threading
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Callable

import pytest
from aiogram import Dispatcher
from aiogram.enums import ParseMode

from awgbot.agent.access import api as access_api
from awgbot.agent.access.model import Who
from awgbot.agent.settings import api as settings_api
from awgbot.agent.settings.model import Zone
from awgbot.agent.updates import api as updates_api
from awgbot.bot import main as bot_main
from awgbot.bot import display, routers
from awgbot.agent import serve as agent_serve
from awgbot.bot.lists import msgs as lists_msgs
from awgbot.bot.lists.msgs import heal
from awgbot.bot.lists.msgs.watch import Watch
from awgbot.bot.place import Place
from awgbot.bot.store import live as live_records
from awgbot.bot.store import meta, open_store
from awgbot.proto.fdio import read_fd as read
from awgbot.proto.errors import RemoteError
from awgbot.bot.tg import pace as tg_pace
from awgbot.bot.tg.alive import Alive
from tests5.bot._agent import Agent, sockdir, until  # noqa: F401 — фикстура
from awgbot.bot.store import sent as sent_journal
from tests5.bot.events._queue import Queue, admin, line, sent_ok
from tests5.kit.tg import ME, Reply, Tg, hang, net, ok, unauthorized

TOKEN = "4242:" + "DUMMY" * 5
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
        .on("deleteWebhook", ok(True)).on("getUpdates", ok([]), hang())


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
        self.part: Any = None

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


def _stored_zone(store: Path) -> str | None:
    """Пояс показа в хранилище; соединение не держится — его держит бот."""
    db = open_store(store)
    try:
        return meta.zone(db)
    finally:
        db.close()


async def test_getme_before_the_welcome_and_polling_after_zone_then_the_profile(sockdir):
    seen: dict[str, Any] = {}
    s = Stand(sockdir, Tg())
    s.tg.on("getMe", noting(lambda: seen.setdefault("hello_at_getme", s.agent.greeter.tries), ok(ME))) \
        .on("deleteMyCommands", ok(True)).on("setMyCommands", ok(True)).on("deleteWebhook", ok(True)) \
        .on("getUpdates", noting(lambda: seen.setdefault("at_poll", (
            s.agent.greeter.tries, len(s.settings.calls_of("zone")), list(s.tg.names()))), ok([])), hang())
    await s.agent.start()
    try:
        s.run()
        await until(lambda: s.polls() >= 2)
        assert seen["hello_at_getme"] == 0, "getMe — до привета"
        tries, zones, before = seen["at_poll"]
        assert tries >= 1 and zones == 1, "опрос — после привета и пояса"
        assert "deleteWebhook" in before, "до опроса снят вебхук"
        await until(lambda: "setMyCommands" in s.tg.names())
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
        assert not s.task.done() and s.tg.names().count("getMe") == 1, \
            "опрос не поднимался заново и взял ответ getMe старта, а не спросил второй раз"
        await until(lambda: len(s.settings.calls_of("zone")) == 2)


async def test_a_new_zone_after_reconnect_reaches_the_store(sockdir):
    other = Zone(name="Europe/Moscow", source="conf", host="UTC")
    async with stand(sockdir, _tg()) as s:
        s.settings.answer("zone", other)
        s.run()
        await until(lambda: len(s.agent.named) == 1 and s.polls() >= 1)
        await s.agent.stop()
        await s.agent.start()
        # Запись пояса идёт после ответа агента отдельной задачей: второй вызов — ещё не запись, ждать её саму.
        await until(lambda: _stored_zone(s.store) == "Europe/Moscow")
        s.stop.set()
        assert await s.code() == 0
    assert _stored_zone(s.store) == "Europe/Moscow"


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


async def test_an_unreachable_telegram_at_the_start_keeps_the_own_number_in_the_ui_part(sockdir):
    async with stand(sockdir, _tg(net(connect=False))) as s:
        s.run()
        await until(lambda: len(s.agent.named) == 1)
        assert s.agent.named[0].bot_id is None
        fd = await asyncio.to_thread(s.agent.ui().ui_export)
        try:
            assert json.loads(read(fd))["bot"] == 4242, "номер своего бота — из токена, а не из getMe"
        finally:
            os.close(fd)


async def test_a_token_not_in_form_has_no_ui_part(sockdir):
    async with stand(sockdir, _tg(), token="not-a-token") as s:
        s.run()
        await until(lambda: len(s.agent.named) == 1)
        with pytest.raises(RemoteError) as out:
            await asyncio.to_thread(s.agent.ui().ui_export)
        assert out.value.name == "unavailable"




@pytest.mark.parametrize("caps", [(), ("gateway",)])
async def test_without_a_supported_role_word_the_code_is_1(sockdir, caps):
    async with stand(sockdir, _tg(), caps=caps) as s:
        s.run()
        assert await s.code() == 1
        assert s.polls() == 0


def _foreign_base(path: Path) -> bytes:
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE ui_state (chat_id INTEGER PRIMARY KEY)")
    con.commit()
    con.close()
    return path.read_bytes()


async def test_a_foreign_store_gives_code_2_and_is_not_touched(sockdir):
    async with stand(sockdir, _tg()) as s:
        s.store.mkdir(mode=0o700)
        foreign = s.store / "ui.db"
        before = _foreign_base(foreign)
        s.run()
        assert await s.code() == 2
        assert foreign.read_bytes() == before
        assert s.tg.sent == [] and s.agent.greeter.tries == 0, "до хранилища — ни Telegram, ни агента"


def test_threads_cover_the_agent_share_the_store_the_batch_wait_the_resolver_and_the_fingerprint():
    assert bot_main.THREADS >= bot_main.AGENT_CALLS + 4
    assert bot_main.THREADS > 5, "стандартный исполнитель на одном ядре — пять нитей"


def test_the_agent_calls_are_the_bot_share_at_the_agent():
    assert bot_main.AGENT_CALLS == agent_serve.SHARES["bot"]


UPDATE = {"update_id": 1, "message": {"message_id": 7, "date": 0, "chat": {"id": 42, "type": "private"},
                                      "from": {"id": 42, "is_bot": False, "first_name": "A"}, "text": "hi"}}


def _slow_handler(monkeypatch: pytest.MonkeyPatch, enter: Callable[[], Any]) -> None:
    """Каждое обновление держит обработчик, пока не отпустит `enter()` (корутина); вход и маршруты не зовутся."""
    real = routers.make_dispatcher

    def spy(word: str, **kw: Any) -> Dispatcher:
        dp = real(word, **kw)

        async def hold(handler: Any, event: Any, data: Any) -> None:
            await enter()
        dp.update.middleware(hold)
        return dp
    monkeypatch.setattr(routers, "make_dispatcher", spy)


def _leftovers() -> list[str]:
    names = ("_polling", "_process_update", "feed_update")
    return [repr(t) for t in asyncio.all_tasks() if any(n in repr(t.get_coro()) for n in names)]


async def test_stop_lets_a_started_handler_finish_before_the_link_closes(sockdir, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="aiogram.dispatcher")
    release = asyncio.Event()
    seen: list[bool] = []
    s = Stand(sockdir, _tg().reset("getUpdates").on("getUpdates", ok([UPDATE]), hang()))

    async def enter() -> None:
        seen.append(True)
        await release.wait()
        seen.append(not s.agent.peers[-1].closed)
    _slow_handler(monkeypatch, enter)
    await s.agent.start()
    try:
        s.run()
        await until(lambda: seen == [True])
        s.stop.set()
        await until(lambda: "Polling stopped" in caplog.text)
        assert not s.task.done(), "остановка ждёт начатый обработчик"
        release.set()
        assert await s.code() == 0
        assert seen == [True, True], "обработчик дошёл до конца при живом соединении"
        assert _leftovers() == [], "после остановки нет задач опроса и обработчиков"
    finally:
        s.stop.set()
        await asyncio.gather(*(t for t in [s.task] if t is not None), return_exceptions=True)
        await s.agent.stop()


async def test_a_handler_past_the_limit_is_taken_off_and_the_stop_still_ends(sockdir, monkeypatch):
    seen: list[str] = []

    async def enter() -> None:
        seen.append("in")
        await asyncio.Event().wait()
    _slow_handler(monkeypatch, enter)
    async with stand(sockdir, _tg().reset("getUpdates").on("getUpdates", ok([UPDATE]), hang())) as s:
        s.run(step_s=0.2)
        await until(lambda: seen == ["in"])
        s.stop.set()
        assert await s.code() == 0
        assert _leftovers() == []
        await until(lambda: s.agent.peers[0].closed)


async def test_a_stop_while_waiting_for_the_agent_gives_code_0(sockdir, caplog):
    caplog.set_level(logging.INFO, logger="awgbot.bot")
    s = Stand(sockdir, _tg())
    s.run()
    await until(lambda: "агента нет на сокете" in caplog.text)
    s.stop.set()
    assert await s.code() == 0
    assert s.polls() == 0 and s.tg.closed >= 1


async def test_a_stop_while_telegram_hangs_on_getme_gives_code_0(sockdir):
    async with stand(sockdir, _tg(hang())) as s:
        s.run()
        await until(lambda: "getMe" in s.tg.names())
        s.stop.set()
        assert await s.code() == 0
        assert s.agent.greeter.tries == 0, "SIGTERM не ждёт getMe и до агента не дошёл"


async def test_a_webhook_left_on_the_token_is_removed_and_a_refusal_does_not_stop_polling(sockdir):
    tg = _tg().reset("deleteWebhook").on("deleteWebhook", net(connect=True))
    async with stand(sockdir, tg) as s:
        s.run()
        await until(lambda: s.polls() >= 1)
        sent = [m for m in s.tg.sent if m.__api_method__ == "deleteWebhook"]
        assert sent and sent[0].drop_pending_updates is False, "очередь обновлений не сбрасывается"


async def test_the_server_shows_the_profile_and_sets_the_menu(sockdir):
    tg = _tg().on("getMyName", ok({"name": "Old"})).on("setMyName", ok(True)) \
        .on("getMyDescription", ok({"description": "D"})).on("getMyShortDescription", ok({"short_description": "S"}))
    async with stand(sockdir, tg, caps=("server",)) as s:
        s.conf.mkdir()
        (s.conf / display.FILE).write_text('bot_identity:\n  name: "Alpha"\n', encoding="utf-8")
        s.run()
        await until(lambda: "setMyCommands" in s.tg.names())
        assert "setMyName" in s.tg.names()


def test_the_bot_speaks_html_without_link_previews():
    bot = bot_main._bot(TOKEN, Tg)
    assert bot is not None
    assert bot.default.parse_mode == ParseMode.HTML and bot.default.link_preview_is_disabled is True


async def test_a_store_that_is_not_a_base_is_put_aside_and_the_bot_starts_clean(sockdir, caplog):
    caplog.set_level(logging.WARNING, logger="awgbot.bot.store")
    async with stand(sockdir, _tg()) as s:
        s.store.mkdir(mode=0o700)
        (s.store / "ui.db").write_bytes(b"not a database at all" * 8)
        s.run(now=lambda: 0.0)
        await until(lambda: s.polls() >= 1)
        aside = s.store / "ui.db.broken-19700101000000"
        assert aside.read_bytes() == b"not a database at all" * 8
        assert "ui.db.broken-19700101000000" in caplog.text


async def test_a_store_that_cannot_be_opened_gives_code_1(sockdir):
    async with stand(sockdir, _tg()) as s:
        (s.store / "ui.db").mkdir(parents=True)
        s.run()
        assert await s.code() == 1
        assert s.tg.sent == [] and s.agent.greeter.tries == 0


def test_the_store_is_opened_before_aiogram_is_imported(tmp_path):
    import subprocess
    import sys
    _foreign_base(tmp_path / "ui.db")
    code = ("import asyncio, sys; from pathlib import Path; from awgbot.bot import main; "
            "rc = asyncio.run(main.run('4242:x', store=Path(sys.argv[1]))); "
            "print(rc, 'aiogram' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code, str(tmp_path)], capture_output=True, text=True,
                         cwd=str(Path(__file__).resolve().parents[2]), timeout=60)
    assert out.stdout.split() == ["2", "False"], out.stderr


# ── посредники сессии ──

async def test_the_session_carries_alive_before_the_message_watch_once_polling_runs(sockdir):
    async with stand(sockdir, _tg()) as s:
        s.run()
        await until(lambda: s.polls() >= 1)
        kinds = [type(m) for m in s.tg.middleware]
        assert Alive in kinds and Watch in kinds and kinds.index(Alive) < kinds.index(Watch)


async def test_a_stop_with_a_429_retry_waiting_ends_within_the_step_and_takes_it_off(sockdir, monkeypatch):
    caught: dict[str, Any] = {}
    real = lists_msgs.attach

    def spy(bot: Any, db: Any, *, spawn: Any, **kw: Any) -> None:
        caught.update(bot=bot, db=db, spawn=spawn)
        real(bot, db, spawn=spawn, **kw)
    monkeypatch.setattr(lists_msgs, "attach", spy)
    async with stand(sockdir, _tg()) as s:
        s.run(step_s=0.2)
        await until(lambda: s.polls() >= 1 and "spawn" in caught)
        # темп стендов не спит (`conftest`), а повтор здесь обязан ждать: иначе он кончится сам раньше остановки
        monkeypatch.setattr(tg_pace.of(caught["bot"]), "sleep", asyncio.sleep)
        caught["spawn"](heal._retry_later(caught["bot"], caught["db"], 5550001, 101, heal.RETRY_MAX_S,
                                          now=datetime.now(timezone.utc), tz=timezone.utc, aged="keep"))
        await until(lambda: _retries() != [])
        retry = _retries()[0]
        loop = asyncio.get_running_loop()
        await asyncio.sleep(0.05)
        assert not retry.done()
        t0 = loop.time()
        s.stop.set()
        assert await s.code() == 0
        assert loop.time() - t0 < 0.2 * 4 and retry.cancelled()


def _retries() -> list[asyncio.Task[Any]]:
    return [t for t in asyncio.all_tasks() if "_retry_later" in repr(t.get_coro())]


# ── цикл очереди событий и крюки привета ──

def _queue(s: Stand) -> Queue:
    """Очередь событий, адреса и часть интерфейса у подставного агента стенда (до его старта)."""
    from awgbot.agent.channels.telegram import api as telegram_api
    from awgbot.agent.identity import api as identity_api
    from awgbot.agent.notify.eventq import api as eventq_api
    q = Queue()
    s.agent.module("notify.eventq", _narrow(eventq_api.Api, "wait", "waiting", "ack")) \
        .answer_with("wait", q.wait).answer_with("waiting", q.waiting).answer_with("ack", q.ack)
    s.agent.module("identity", _narrow(identity_api.Api, "get", "admin")).answer("admin", admin(77))
    s.part = s.agent.module("channels.telegram", _narrow(telegram_api.Api, "ui_pending", "ui_take", "ui_taken")) \
        .answer("ui_pending", None)
    return q


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


def _sending() -> Tg:
    return _tg().on("sendMessage", sent_ok()).on("editMessageText", sent_ok(900))


async def _down(s: Stand) -> None:
    s.stop.set()
    await asyncio.gather(*(t for t in [s.task] if t is not None), return_exceptions=True)
    await s.agent.stop()


async def test_the_event_loop_runs_with_the_dispatcher_and_delivers(sockdir):
    s = Stand(sockdir, _sending())
    q = _queue(s)
    q.put(line(1))
    await s.agent.start()
    try:
        s.run()
        await until(lambda: q.acks == [((1,), "delivered")])
        assert [int(m.chat_id) for m in s.tg.sent if m.__api_method__ == "sendMessage"] == [77]
        assert {a for o, a in s.agent.actors if o.startswith("notify.eventq.")} == {"adapter:telegram"}
    finally:
        await _down(s)


async def test_without_a_dispatcher_there_is_no_event_loop(sockdir):
    s = Stand(sockdir, _tg(unauthorized()))
    q = _queue(s)
    q.put(line(1))
    await s.agent.start()
    try:
        s.run()
        await until(lambda: len(s.part.calls_of("ui_pending")) == 1)
        await until(lambda: len(s.settings.calls_of("zone")) == 1)
        assert q.waits == [] and q.acks == [], "без бота Telegram строки ждут у агента"
    finally:
        await _down(s)


async def test_each_hello_checks_the_journal_takes_the_ui_part_and_fulfils_the_restart(sockdir):
    shown: list[tuple[Place, str]] = []
    zones: list[int] = []

    async def main(bot: Any, place: Place, **data: Any) -> None:
        shown.append((place, data["role"]))
        zones.append(len(s.settings.calls_of("zone")))
    s = Stand(sockdir, _sending())
    q = _queue(s)
    s.agent._modules[0][2].reset("whoami").answer("whoami", replace(WHO, roles=["admin"]))
    db = open_store(s.store)
    meta.set_restart(db, 77, 555)
    db.close()
    await s.agent.start()
    try:
        s.run(show_main=main)
        await until(lambda: shown == [(Place(77), "admin")] and q.waitings == 1)
        edits = [m for m in s.tg.sent if m.__api_method__ == "editMessageText"]
        assert [(int(m.chat_id), m.message_id) for m in edits] == [(77, 555)]
        assert len(s.part.calls_of("ui_pending")) == 1
        db = open_store(s.store)
        meta.set_restart(db, 77, 556)
        db.close()
        await s.agent.stop()
        await s.agent.start()
        await until(lambda: len(shown) == 2 and q.waitings == 2 and len(s.part.calls_of("ui_pending")) == 2)
        await until(lambda: 0 in q.waits[1:])
        assert zones == [1, 2], "главная на привете — после пояса"
        assert [a for o, a in s.agent.actors if o == "access.whoami"][-2:] == ["telegram:77"] * 2, \
            "главная обещания — от имени человека чата"
    finally:
        await _down(s)


async def test_a_record_of_a_run_the_agent_does_not_know_is_closed_on_the_start_or_the_next_hello(sockdir):
    """База бота вернулась снимком посреди хода. Агент на старте не ответил — запись цела и снимается следующим приветом."""
    def held() -> int | None:
        db = open_store(s.store)
        try:
            return live_records.of(db, "fleet:dead", 77)
        finally:
            db.close()
    s = Stand(sockdir, _sending())
    _queue(s)
    s.updates.refuse("run", "unavailable", {})
    db = open_store(s.store)
    live_records.bind(db, "fleet:dead", 77, 555, "2026-11-05T14:05:00+03:00")
    db.close()
    await s.agent.start()
    try:
        s.run()
        await until(lambda: len(s.updates.calls_of("run")) == 1 and s.polls() >= 1)
        assert held() == 555, "не узнать — не закрывать"
        s.updates.reset("run").answer("run", None)
        await s.agent.stop()
        await s.agent.start()
        await until(lambda: held() is None)
    finally:
        await _down(s)


async def test_sigterm_while_waiting_ends_with_code_0_and_the_journal_intact(sockdir):
    s = Stand(sockdir, _sending())
    q = _queue(s)
    q.refuse_ack = 100
    q.put(line(3))
    await s.agent.start()
    try:
        s.run(signals=True, step_s=0.5)
        await until(lambda: len(q.acks) >= 1)
        q.block = threading.Event()
        await until(lambda: len(q.waits) >= 2)
        os.kill(os.getpid(), signal.SIGTERM)
        assert await s.code() == 0
    finally:
        if q.block is not None:
            q.block.set()
        await _down(s)
    e = line(3)
    db = open_store(s.store)
    try:
        key = (3, 3, str(e.kind), str(e.at))
        assert sent_journal.chats(db, [key]) == {key: frozenset({77})}, "отправленное без исхода — в журнале"
    finally:
        db.close()


def _stored_gateways(store: Path) -> bool:
    db = open_store(store)
    try:
        return meta.gateways(db)
    finally:
        db.close()


async def test_the_gateways_mark_is_read_once_per_hello_and_reaches_the_store(sockdir):
    from awgbot.agent.routing import api as routing_api
    from awgbot.agent.slots import api as slots_api
    from tests5.bot.gateways._stand import WORKING
    from tests5.bot.test_admin_panel import _slot
    s = Stand(sockdir, _tg(), caps=("server", "slots", "routing"))
    slots = s.agent.module("slots", _narrow(slots_api.Api, "list")).answer("list", [_slot(1, "gw1")])
    engine = s.agent.module("routing", _narrow(routing_api.Api, "engine")).answer("engine", replace(
        WORKING, provisioned=False, awake=False, working=False, why="not_provisioned"))
    await s.agent.start()
    try:
        s.run()
        await until(lambda: s.polls() >= 1 and len(s.agent.named) == 1)
        assert len(slots.calls_of("list")) == 1 and _stored_gateways(s.store) is True, "до опроса — одно чтение"
        assert engine.calls_of("engine") == [], "шлюз есть — о доступе не спрашивают"
        slots.reset("list").answer("list", [])
        await s.agent.stop()
        await s.agent.start()
        await until(lambda: _stored_gateways(s.store) is False)
        assert len(slots.calls_of("list")) == 2
    finally:
        s.stop.set()
        await asyncio.gather(*(t for t in [s.task] if t is not None), return_exceptions=True)
        await s.agent.stop()
