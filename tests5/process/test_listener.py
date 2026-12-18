"""Слушатель сокета агента над ролью сервера и шлюза: настоящий `UnixServer`, клиент бота — `connect_unix` с подставным
исполнителем порта интерфейса на своей стороне. Представился бот — исполнение порта стоит и адаптер назван; соединение
закрылось — снято, ровно один раз и при любом конце соединения. Классы подключений по uid, проверки каталога сокета,
ожидание начатого обновления адаптера при остановке и мост синхронного вызова.
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
import stat
import struct
import threading
from types import SimpleNamespace
from typing import Any, Awaitable, Callable

import pytest

from awgbot.agent import serve
from awgbot.agent.channels.telegram import api as telegram_api, serves as telegram_serves
from awgbot.agent.channels.telegram.model import AdapterInfo, BotIdentity, UiLoaded
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.idem import DbIdem
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.transport.bridge import Bridge
from awgbot.proto.transport.fds import Cred
from awgbot.proto.transport.local import UnixServer, connect_unix
from awgbot.proto.transport.peer import Peer
from awgbot.proto.types import BotToken, Fd
from tests5.roles._make import LIMIT_S, Rig


class FakeUi(telegram_api.Ui):
    """Бот на своей стороне соединения: называет себя номером и именем либо отказывает."""

    def __init__(self, number: int = 4242, name: str = "Alpha", refuse: bool = False) -> None:
        self.number, self.name, self.refuse = number, name, refuse
        self.asked = threading.Event()
        self.hold = threading.Event()
        self.hold.set()

    def identity(self) -> AdapterInfo:
        self.asked.set()
        self.hold.wait(LIMIT_S)
        if self.refuse:
            raise ApiError("unavailable", {"why": "busy"})
        return AdapterInfo(provider="telegram", bot_id=self.number, username=self.name.lower(), name=self.name,
                           ok=True)

    def getme(self, token: BotToken) -> BotIdentity | None:
        return None

    def ui_export(self) -> Fd:
        raise ApiError("failed", {"why": "no_part"})

    def ui_import(self, part: Fd) -> UiLoaded:
        return UiLoaded(why="")


async def until(fact: Callable[[], bool]) -> None:
    """Ждать факта до предела провала."""
    for _ in range(int(LIMIT_S / 0.01)):
        if fact():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("факт не наступил")


async def bot(path: str, ui: FakeUi) -> tuple[Peer, asyncio.Task[None]]:
    own = Dispatcher(classes=frozenset({"agent"}), primary=frozenset({"agent"}))
    own.add(serve.BOT, telegram_api.Ui, ui)
    peer, task = await connect_unix(path, part="bot", via=serve.PART, dispatcher=own, shares={"agent": 2},
                                    peer_class="agent")
    await peer.hello()
    return peer, task


async def gone(peer: Peer, task: asyncio.Task[None]) -> None:
    peer.shut()
    await asyncio.gather(task, return_exceptions=True)


def absent(rig: Rig) -> bool:
    return isinstance(rig.assembled.ui.get(), telegram_serves.NoUi)


def channel(rig: Rig) -> Any:
    return rig.assembled.of("channels.telegram").api


def listen(rig: Rig, path: str, seat: serve.Seat | None, *, bot_uid: int | None = None) -> UnixServer:
    return serve.listener(rig.assembled, bot_uid=bot_uid if bot_uid is not None else os.getuid(),
                          idem=DbIdem(rig.kernel), log=ActionLog(rig.kernel), seat=seat, path=path)


async def serving(rig: Rig, sockdir: str, body: Callable[[str, UnixServer, serve.Seat], Awaitable[None]], *,
                  bot_uid: int | None = None) -> None:
    path = os.path.join(sockdir, "run", "agent.sock")
    seat = serve.Seat(rig.assembled)
    server = listen(rig, path, seat, bot_uid=bot_uid)
    await server.start()
    try:
        await body(path, server, seat)
    finally:
        await server.close()
        assert await seat.drain(LIMIT_S)


# ── исполнение порта бота ────────────────────────────────────────────────────

@pytest.mark.parametrize("rig", ["server"], indirect=True)
async def test_a_greeted_bot_plugs_the_port_and_names_the_adapter_and_its_close_unplugs(rig, sockdir):
    async def body(path: str, server: UnixServer, seat: serve.Seat) -> None:
        assert absent(rig) and not channel(rig).adapter().on
        peer, task = await bot(path, FakeUi())
        await until(lambda: channel(rig).adapter().on)
        assert not absent(rig)
        got = channel(rig).adapter()
        assert (got.number, got.name) == (4242, "Alpha")
        await gone(peer, task)
        await until(lambda: absent(rig))
    await serving(rig, sockdir, body)


@pytest.mark.parametrize("rig", ["server"], indirect=True)
async def test_the_last_greeted_bot_holds_the_port_and_only_its_close_unplugs(rig, sockdir):
    async def body(path: str, server: UnixServer, seat: serve.Seat) -> None:
        first_ui, second_ui = FakeUi(1, "First"), FakeUi(2, "Second")
        first = await bot(path, first_ui)
        await until(lambda: channel(rig).adapter().number == 1)
        second = await bot(path, second_ui)
        await until(lambda: channel(rig).adapter().number == 2)
        await gone(*first)
        await until(lambda: len(server.peers) == 1)
        assert not absent(rig)
        info = await asyncio.to_thread(rig.assembled.ui.get().identity)
        assert info.bot_id == 2, "порт держит второе соединение"
        await gone(*second)
        await until(lambda: absent(rig))
    await serving(rig, sockdir, body)


@pytest.mark.parametrize("rig", ["server"], indirect=True)
async def test_a_refusing_identity_keeps_the_adapter_and_the_connection(rig, sockdir):
    async def body(path: str, server: UnixServer, seat: serve.Seat) -> None:
        ui = FakeUi(refuse=True)
        peer, task = await bot(path, ui)
        await until(ui.asked.is_set)
        assert await seat.drain(LIMIT_S), "обновление адаптера не кончилось"
        assert not channel(rig).adapter().on, "отказ бота — прежняя запись адаптера"
        assert not peer.closed and not absent(rig)
        await gone(peer, task)
    await serving(rig, sockdir, body)


@pytest.mark.parametrize("rig", ["server"], indirect=True)
async def test_a_connection_without_a_class_is_closed_before_the_hello(rig, sockdir):
    async def body(path: str, server: UnixServer, seat: serve.Seat) -> None:
        with pytest.raises(RemoteError):
            await bot(path, FakeUi())
        assert server.peers == () and absent(rig)
    await serving(rig, sockdir, body, bot_uid=os.getuid() + 1)


# ── классы и каталог сокета ──────────────────────────────────────────────────

@pytest.mark.parametrize("uid, want", [(0, "cli"), (1000, "bot"), (1001, None), (65534, None)])
def test_the_class_of_a_connection_is_by_uid(uid, want):
    assert serve.classify(1000)(Cred(uid=uid, gid=uid)) == want


def test_the_bot_user_is_not_root():
    with pytest.raises(ValueError):
        serve.classify(0)


def test_a_missing_socket_folder_is_made_for_the_owner_only(rig, sockdir):
    path = os.path.join(sockdir, "run", "agent.sock")
    listen(rig, path, serve.Seat(rig.assembled) if rig.assembled.ui is not None else None,
               bot_uid=os.getuid() + 1)
    st = os.lstat(os.path.dirname(path))
    assert stat.S_IMODE(st.st_mode) == serve.DIR_MODE and st.st_uid == os.geteuid()


@pytest.mark.parametrize("make", ["group_writable", "not_a_folder", "foreign"])
def test_a_bad_socket_folder_is_refused_before_the_socket(rig, sockdir, make):
    here = os.path.join(sockdir, "run")
    if make == "group_writable":
        os.mkdir(here)
        os.chmod(here, 0o770)
    elif make == "not_a_folder":
        open(here, "w").close()
    else:
        here = "/usr"                                            # готовый каталог root: тест идёт не от root
        assert os.lstat(here).st_uid != os.geteuid()
    path = os.path.join(here, "agent.sock")
    with pytest.raises(OSError) as e:
        listen(rig, path, serve.Seat(rig.assembled) if rig.assembled.ui is not None else None,
               bot_uid=os.getuid() + 1)
    assert type(e.value) is OSError, "отказал не разбор каталога, а система"
    assert not os.path.lexists(path)


# ── снятие исполнения ────────────────────────────────────────────────────────

def counted_gone(monkeypatch: pytest.MonkeyPatch, *, broken: bool = False) -> list[Peer]:
    """Вызовы `Seat.gone`; `broken` — обработчик падает после счёта."""
    calls: list[Peer] = []
    real = serve.Seat.gone

    def gone(self: serve.Seat, peer: Peer) -> None:
        calls.append(peer)
        if broken:
            raise RuntimeError("сбой обработчика")
        real(self, peer)
    monkeypatch.setattr(serve.Seat, "gone", gone)
    return calls


@pytest.mark.parametrize("rig", ["server"], indirect=True)
async def test_closing_the_server_unplugs_the_port_once(rig, sockdir, monkeypatch):
    calls = counted_gone(monkeypatch)
    path = os.path.join(sockdir, "run", "agent.sock")
    seat = serve.Seat(rig.assembled)
    server = listen(rig, path, seat)
    await server.start()
    peer, task = await bot(path, FakeUi())
    await until(lambda: channel(rig).adapter().on)
    await server.close()
    assert absent(rig) and len(calls) == 1
    await asyncio.gather(task, return_exceptions=True)
    assert await seat.drain(LIMIT_S)


@pytest.mark.parametrize("rig", ["server"], indirect=True)
async def test_a_reset_connection_unplugs_the_port_once(rig, sockdir, monkeypatch):
    calls = counted_gone(monkeypatch)

    async def body(path: str, server: UnixServer, seat: serve.Seat) -> None:
        peer, task = await bot(path, FakeUi())
        await until(lambda: channel(rig).adapter().on)
        raw = peer._link._sock                                   # обрыв без закрытия по правилам: RST
        raw.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        raw.close()
        await until(lambda: absent(rig) and server.peers == ())
        await gone(peer, task)
    await serving(rig, sockdir, body)
    assert len(calls) == 1, "закрытие сервера позвало обработчик второй раз"


@pytest.mark.parametrize("rig", ["server"], indirect=True)
async def test_a_connection_that_never_said_hello_does_not_unplug(rig, sockdir, monkeypatch):
    calls = counted_gone(monkeypatch)

    async def body(path: str, server: UnixServer, seat: serve.Seat) -> None:
        holder = await bot(path, FakeUi())
        await until(lambda: channel(rig).adapter().on)
        mute, task = await connect_unix(path, part="bot", via=serve.PART)
        await until(lambda: len(server.peers) == 2)
        await gone(mute, task)
        await until(lambda: len(server.peers) == 1)
        assert calls == [] and not absent(rig)
        await gone(*holder)
        await until(lambda: absent(rig))
    await serving(rig, sockdir, body)
    assert len(calls) == 1


@pytest.mark.parametrize("rig", ["server"], indirect=True)
async def test_a_failing_close_handler_leaves_the_server_serving(rig, sockdir, monkeypatch, caplog):
    calls = counted_gone(monkeypatch, broken=True)

    async def body(path: str, server: UnixServer, seat: serve.Seat) -> None:
        await gone(*await bot(path, FakeUi(1, "First")))
        await until(lambda: server.peers == ())
        assert len(calls) == 1
        assert any(r.levelno == logging.ERROR and r.name == "awgbot.proto" for r in caplog.records)
        second = await bot(path, FakeUi(2, "Second"))
        await until(lambda: channel(rig).adapter().number == 2)
        await gone(*second)
    with caplog.at_level(logging.ERROR, logger="awgbot.proto"):
        await serving(rig, sockdir, body)


@pytest.mark.parametrize("rig", ["server"], indirect=True)
async def test_a_terminal_connection_does_not_plug_the_port(rig, monkeypatch):
    called: list[int] = []
    monkeypatch.setattr(channel(rig), "adapter_up", lambda: called.append(1))
    seat = serve.Seat(rig.assembled)
    await seat.up(SimpleNamespace(session=SimpleNamespace(client="cli"), closed=False))
    assert await seat.drain(LIMIT_S)
    assert absent(rig) and called == []


# ── остановка: начатое обновление адаптера ───────────────────────────────────

def watched_up(rig: Rig, monkeypatch: pytest.MonkeyPatch,
               release: threading.Event | None = None) -> tuple[threading.Event, threading.Event]:
    """`adapter_up` модуля канала с отметками начала и конца; `release` — ждёт его перед настоящим."""
    started, ended = threading.Event(), threading.Event()
    api = channel(rig)
    real = api.adapter_up

    def up() -> Any:
        started.set()
        try:
            if release is not None:
                assert release.wait(LIMIT_S)
            return real()
        finally:
            ended.set()
    monkeypatch.setattr(api, "adapter_up", up)
    return started, ended


@pytest.mark.parametrize("rig", ["server"], indirect=True)
async def test_after_the_server_closes_the_seat_waits_for_the_adapter_update(rig, sockdir, monkeypatch):
    _, ended = watched_up(rig, monkeypatch)
    path = os.path.join(sockdir, "run", "agent.sock")
    seat = serve.Seat(rig.assembled)
    server = listen(rig, path, seat)
    await server.start()
    ui = FakeUi()
    ui.hold.clear()                                              # бот не отвечает: обновление идёт
    peer, task = await bot(path, ui)
    await until(ui.asked.is_set)
    await server.close()
    assert await seat.drain(LIMIT_S)
    assert ended.is_set(), "обновление адаптера пережило остановку"
    ui.hold.set()
    await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("rig", ["server"], indirect=True)
async def test_the_seat_says_when_the_adapter_update_outlives_the_limit(rig, sockdir, monkeypatch, caplog):
    release = threading.Event()
    started, ended = watched_up(rig, monkeypatch, release)

    async def body(path: str, server: UnixServer, seat: serve.Seat) -> None:
        peer, task = await bot(path, FakeUi())
        await until(started.is_set)
        with caplog.at_level(logging.WARNING, logger="awgbot.agent.serve"):
            assert not await seat.drain(0.01)
        assert any(r.levelno == logging.WARNING for r in caplog.records)
        release.set()
        assert await seat.drain(LIMIT_S) and ended.is_set()
        await gone(peer, task)
    await serving(rig, sockdir, body)


# ── мост синхронного вызова ──────────────────────────────────────────────────

@pytest.mark.parametrize("rig", ["server"], indirect=True)
async def test_the_bridge_refuses_a_call_from_the_loop_and_relabels_refusals(rig, sockdir):
    async def body(path: str, server: UnixServer, seat: serve.Seat) -> None:
        ui = FakeUi()
        peer, task = await bot(path, ui)
        await until(lambda: len(server.peers) == 1 and server.peers[0].session.greeted)
        bridge = Bridge(server.peers[0], asyncio.get_running_loop(), via=serve.BOT)
        with pytest.raises(RuntimeError):
            bridge.call("bot.identity", {})
        with pytest.raises(TypeError):
            bridge.call_batch([("bot.identity", {})])
        ui.hold.clear()                                          # бот задумался дольше срока вызова
        e = await asyncio.to_thread(lambda: _refusal(bridge, dl=100))
        assert (e.name, e.via) == ("timeout", serve.BOT)
        ui.hold.set()
        await gone(peer, task)
        await until(lambda: server.peers == ())
        e = await asyncio.to_thread(lambda: _refusal(bridge, dl=1000))
        assert (e.name, e.via) == ("unavailable", serve.BOT)
    await serving(rig, sockdir, body)


def _refusal(bridge: Bridge, *, dl: int) -> RemoteError:
    try:
        bridge.call("bot.identity", {}, dl=dl)
    except RemoteError as e:
        return e
    raise AssertionError("мост ответил, а ждали отказ")


@pytest.mark.parametrize("rig", ["gateway"], indirect=True)
def test_gateway_listener_has_no_bot_seat_or_client_class(rig, sockdir):
    uid = os.getuid() + 1
    server = listen(rig, os.path.join(sockdir, "run", "agent.sock"), None, bot_uid=uid)
    assert rig.assembled.ui is None
    assert server._classify(Cred(uid=uid, gid=uid)) is None
    assert server._classify(Cred(uid=0, gid=0)) == "cli"
    assert server._on_peer is None and server._on_gone is None
