"""Сервер локального сокета (proto/transport/local.py: UnixServer, connect_unix):
каталог и права, приём соединений, потолки, обработчик соединения.

Цена ошибки: сокет в каталоге, куда пишет группа, — подмена пути чужим
процессом; сервер без привета — части разных поставок, говорящие друг с
другом; цикл приёма, умерший на EMFILE или на сбое `classify`, — агент, к
которому больше никто не подключится до перезапуска; соединения класса без
потолка — бот, открывший тысячу соединений; молчащее соединение, висящее
вечно, — занятый слот потолка; `close()`, снявший чужой файл, — сокет
нового экземпляра, удалённый старым.
"""
import asyncio
import errno
import logging
import os
import stat
import time

import pytest

from awgbot.common import timeouts
from awgbot.proto.dispatch import Dispatcher, read
from awgbot.proto.errors import ApiError
from awgbot.proto.transport.local import UnixServer, connect_unix
from tests.protokit import BOT_ACTOR, SHARES, make_dispatcher, sock_dir

pytestmark = pytest.mark.unit


def _make(path, d=None, **kw):
    d = d if d is not None else make_dispatcher()[0]
    kw.setdefault("shares", SHARES)
    kw.setdefault("classify", lambda cred: "bot")
    return UnixServer(path, d, part="agent", **kw)


async def _until(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > end:
            return False
        await asyncio.sleep(0.01)
    return True


async def _client(path):
    peer, task = await connect_unix(path, part="bot")
    return peer, task


async def _bye(peer, task):
    await peer.aclose()
    await asyncio.gather(task, return_exceptions=True)


def test_server_without_greeter_is_refused():
    d, _ = make_dispatcher(greeter=None)
    with pytest.raises(TypeError):
        _make("/tmp/never", d)


@pytest.mark.parametrize("mode", [0o770, 0o707, 0o777])
async def test_socket_dir_writable_by_others_is_refused(mode):
    """Каталог сокета, куда пишет группа или остальные, — отказ старта: путь
    сокета там может подменить чужой процесс."""
    with sock_dir() as dd:
        os.chmod(dd, mode)
        with pytest.raises(OSError):
            await _make(os.path.join(dd, "s")).start()
        assert not os.path.exists(os.path.join(dd, "s"))


async def test_socket_dir_of_other_owner_is_refused():
    """Каталог чужого владельца (здесь — корень системы) — отказ."""
    if os.geteuid() == 0:
        pytest.skip("под root каталог / свой")
    with pytest.raises(OSError):
        await _make("/awg-never-created.sock").start()


async def test_socket_dir_mode_755_is_fine():
    with sock_dir() as dd:
        os.chmod(dd, 0o755)
        s = _make(os.path.join(dd, "s"))
        await s.start()
        await s.close()


async def test_socket_group_is_set():
    groups = [os.getgid()] + [g for g in os.getgroups() if g != os.getgid()]
    with sock_dir() as dd:
        for gid in groups[:2]:
            path = os.path.join(dd, f"s{gid}")
            s = _make(path, group=gid)
            await s.start()
            try:
                st = os.stat(path)
                assert st.st_gid == gid and stat.S_IMODE(st.st_mode) == 0o660
            finally:
                await s.close()


async def test_close_removes_only_its_own_inode():
    """На пути сокета уже чужой файл (новый экземпляр занял путь) — `close()` его не трогает."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = _make(path)
        await s.start()
        os.unlink(path)
        with open(path, "w") as f:
            f.write("чужое")
        await s.close()
        with open(path) as f:
            assert f.read() == "чужое"


async def test_close_removes_own_socket():
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = _make(path)
        await s.start()
        await s.close()
        assert not os.path.lexists(path)


async def test_accept_loop_survives_emfile(monkeypatch):
    """Дескрипторы кончились на приёме — цикл приёма живёт: следующий клиент обслужен."""
    loop = asyncio.get_running_loop()
    real = loop.sock_accept
    failed = []

    async def flaky(sock):
        if not failed:
            failed.append(1)
            raise OSError(errno.EMFILE, "Too many open files")
        return await real(sock)

    monkeypatch.setattr(loop, "sock_accept", flaky)
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = _make(path)
        await s.start()
        try:
            peer, task = await _client(path)
            await asyncio.wait_for(peer.hello(), 5)
            assert failed == [1]
            n, _ = await peer.call("items.echo", {"n": 4}, actor=BOT_ACTOR)
            assert n == 4
            await _bye(peer, task)
        finally:
            await s.close()


async def test_accept_loop_survives_classify_failure():
    calls = []

    def classify(cred):
        calls.append(cred)
        if len(calls) == 1:
            raise RuntimeError("сбой справочника групп")
        return "bot"

    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = _make(path, classify=classify)
        await s.start()
        try:
            first, t1 = await _client(path)
            with pytest.raises(ApiError) as ei:
                await first.hello()
            assert ei.value.name == "unavailable"
            second, t2 = await _client(path)
            await second.hello()
            n, _ = await second.call("items.echo", {"n": 5}, actor=BOT_ACTOR)
            assert n == 5
            await _bye(first, t1)
            await _bye(second, t2)
        finally:
            await s.close()


async def test_peers_per_class_are_capped():
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = _make(path, max_peers={"bot": 2})
        await s.start()
        try:
            ok = [await _client(path) for _ in range(2)]
            for p, _ in ok:
                await p.hello()
            extra, t = await _client(path)
            with pytest.raises(ApiError) as ei:
                await extra.hello()
            assert ei.value.name == "unavailable" and len(s.peers) == 2
            for p, task in ok + [(extra, t)]:
                await _bye(p, task)
        finally:
            await s.close()


async def test_default_cap_is_eight():
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = _make(path)
        await s.start()
        try:
            conns = [await _client(path) for _ in range(9)]
            results = await asyncio.gather(*(p.hello() for p, _ in conns), return_exceptions=True)
            refused = [r for r in results if isinstance(r, ApiError)]
            assert len(refused) == 1 and refused[0].name == "unavailable", results
            for p, task in conns:
                await _bye(p, task)
        finally:
            await s.close()


async def test_silent_connection_is_closed_after_hello_deadline(monkeypatch):
    """Соединение, не сказавшее привет за срок, закрыто — слот потолка не занят вечно."""
    monkeypatch.setattr(timeouts, "LOCAL_HELLO", 0.1)
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = _make(path)
        await s.start()
        try:
            peer, task = await _client(path)
            assert await _until(lambda: len(s.peers) == 1)
            assert await _until(lambda: not s.peers, 4), "молчащее соединение живо"
            await asyncio.wait_for(task, 3)
            assert peer.closed
        finally:
            await s.close()


class Ui:
    @read
    def ping(self, n: int) -> int:
        return n + 1


async def test_on_peer_runs_alongside_reading_and_can_call_the_client():
    """Обработчик соединения идёт одновременно с чтением: из него можно позвать
    операцию клиента и получить ответ (иначе ответ ждал бы конца обработчика)."""
    got = []

    async def on_peer(peer):
        for _ in range(300):
            if peer.session.greeted:
                break
            await asyncio.sleep(0.01)
        value, _ = await peer.call("ui.ping", {"n": 41}, dl=2000)
        got.append(value)

    cd = Dispatcher(classes=frozenset({"agent"}), primary=frozenset({"agent"}))
    cd.add("ui", Ui())
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = _make(path, on_peer=on_peer)
        await s.start()
        try:
            peer, task = await connect_unix(path, part="bot", dispatcher=cd, peer_class="agent", shares={"agent": 1})
            await peer.hello()
            assert await _until(lambda: got == [42]), got
            await _bye(peer, task)
        finally:
            await s.close()


async def test_on_peer_failure_is_logged_and_connection_lives(caplog):
    async def on_peer(peer):
        raise RuntimeError("обработчик соединения упал")

    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = _make(path, on_peer=on_peer)
        await s.start()
        try:
            with caplog.at_level(logging.ERROR, logger="awgbot.proto"):
                peer, task = await _client(path)
                await peer.hello()
                n, _ = await peer.call("items.echo", {"n": 1}, actor=BOT_ACTOR)
            assert n == 1
            assert any(r.exc_info for r in caplog.records), "сбой обработчика не в журнале"
            await _bye(peer, task)
        finally:
            await s.close()


async def test_connect_unix_own_ops_need_peer_class_and_shares():
    cd = Dispatcher(classes=frozenset({"agent"}), primary=frozenset({"agent"}))
    cd.add("ui", Ui())
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        for kw in ({}, {"peer_class": "agent"}, {"shares": {"agent": 1}}):
            with pytest.raises(TypeError):
                await connect_unix(path, part="bot", dispatcher=cd, **kw)


async def test_connect_unix_on_notify_gets_server_notifications():
    got = []

    async def on_notify(req):
        got.append((req.method, req.params))

    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = _make(path)
        await s.start()
        try:
            peer, task = await connect_unix(path, part="bot", on_notify=on_notify)
            await peer.hello()
            assert await _until(lambda: bool(s.peers))
            await s.peers[0].notify("events.push", {"seq": 7})
            assert await _until(lambda: got == [("events.push", {"seq": 7})]), got
            await _bye(peer, task)
        finally:
            await s.close()
