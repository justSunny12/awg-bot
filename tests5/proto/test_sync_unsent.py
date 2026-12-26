"""Синхронный клиент (proto/transport/sync.py): запрос, который не ушёл, и
запрос, который ушёл и остался без ответа, — разные отказы.

`unavailable{why: unsent}` — строка запроса не ушла (сосед закрыл
простаивающее соединение, перезапустившись): сосед её не исполнял, повтор
безопасен и для действия. Обрыв после отправки — `why: io`: исход неизвестен.
Отправка, упёршаяся в срок (сосед на месте, но не читает), — `timeout`.

Цена ошибки: обрыв после отправки, выданный за `unsent`, — действие, которое
повторяющая сторона исполнит дважды; `unsent`, выданный за `io`, — вызов,
упавший в секунды перезапуска core, хотя его можно было просто повторить.
"""
import asyncio
import os
import socket
import threading

import pytest

from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.local import UnixServer
from awgbot.proto.transport.sync import SyncClient
from tests5.proto._kit import BOT_ACTOR, SHARES, make_dispatcher, sock_dir

pytestmark = pytest.mark.unit


async def _server(path, d):
    s = UnixServer(path, d, part="agent", classify=lambda cred: "bot", shares=SHARES)
    await s.start()
    return s


class _Middle:
    """Посредник между клиентом и сервером: привет передаёт в обе стороны, а
    дальше — по режиму. `cut`: строку следующего запроса читает целиком и
    закрывает соединение (сосед запрос получил — ответа не будет). `deaf`: не
    читает ничего, пока тест не отпустит."""

    def __init__(self, front, back, mode):
        self.back = back
        self.mode = mode
        self.got = []
        self.release = threading.Event()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(front)
        self.sock.listen(1)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        conn, _ = self.sock.accept()
        up = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        up.connect(self.back)
        down_r, up_r = conn.makefile("rb"), up.makefile("rb")
        try:
            up.sendall(down_r.readline())                # привет
            conn.sendall(up_r.readline())                # ответ на привет
            if self.mode == "cut":
                self.got.append(down_r.readline())
            else:
                self.release.wait(10)
        finally:
            down_r.close()
            up_r.close()
            conn.close()
            up.close()
            self.sock.close()


async def test_idle_connection_closed_by_a_restart_is_unsent_and_not_executed():
    """Сосед перезапустился, пока соединение простаивало: действие отказывает
    `unsent` и не исполняется; следующий вызов соединяется заново и проходит."""
    d, api = make_dispatcher()
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        s = await _server(path, d)
        c = SyncClient(path, part="bot", via="agent")
        try:
            assert (await asyncio.to_thread(c.call, "items.echo", {"n": 1}, actor=BOT_ACTOR))[0] == 1
            await asyncio.wait_for(s.close(), 10)
            s = await _server(path, d)
            with pytest.raises(RemoteError) as ei:
                await asyncio.to_thread(c.call, "items.add", {"name": "a"}, actor=BOT_ACTOR)
            assert (ei.value.name, ei.value.data.get("why"), ei.value.via) == ("unavailable", "unsent", "agent"), \
                ei.value
            assert ei.value.data.get("op") == "items.add", ei.value.data
            assert api.runs.get("add", 0) == 0, "не ушедший запрос исполнился"
            wire, _ = await asyncio.to_thread(c.call, "items.add", {"name": "a"}, actor=BOT_ACTOR)
            assert wire["id"] == 1 and api.runs["add"] == 1, (wire, api.runs)
        finally:
            c.close()
            await asyncio.wait_for(s.close(), 10)


async def test_cut_after_the_request_was_read_is_io_not_unsent():
    """Сосед прочёл строку запроса и закрыл соединение: исход неизвестен —
    `why: io`, повторять нельзя."""
    d, _ = make_dispatcher()
    with sock_dir() as dd:
        back, front = os.path.join(dd, "s"), os.path.join(dd, "m")
        s = await _server(back, d)
        m = _Middle(front, back, "cut")
        c = SyncClient(front, part="bot", via="agent")
        try:
            with pytest.raises(RemoteError) as ei:
                await asyncio.to_thread(c.call, "items.add", {"name": "a"}, actor=BOT_ACTOR, dl=3000)
            assert (ei.value.name, ei.value.data.get("why")) == ("unavailable", "io"), ei.value
            assert m.got and b'"items.add"' in m.got[0], "посредник не получил запрос — сценарий не тот"
        finally:
            m.release.set()
            c.close()
            m.thread.join(5)
            await asyncio.wait_for(s.close(), 10)


async def test_send_stuck_on_a_deaf_neighbour_is_timeout_not_unsent():
    """Сосед на месте, но не читает, и строка не влезла в буфер сокета:
    отправка упирается в срок — `timeout`, а не `unsent` (иначе повторяющая
    сторона сочла бы соседа отсутствующим и повторила бы)."""
    d, _ = make_dispatcher()
    with sock_dir() as dd:
        back, front = os.path.join(dd, "s"), os.path.join(dd, "m")
        s = await _server(back, d)
        m = _Middle(front, back, "deaf")
        c = SyncClient(front, part="bot", via="agent")
        try:
            with pytest.raises(RemoteError) as ei:
                await asyncio.to_thread(c.call, "items.echo", {"n": 1, "pad": "x" * 900_000},
                                        actor=BOT_ACTOR, dl=200)
            assert ei.value.name == "timeout", ei.value
            assert ei.value.data.get("why") != "unsent", ei.value
        finally:
            m.release.set()
            c.close()
            m.thread.join(5)
            await asyncio.wait_for(s.close(), 10)


async def test_refused_hello_is_still_connect():
    """Отказ на привете (сосед закрыл соединение, не ответив) — `why: connect`,
    как и отказ соединения: запрос ещё не отправлялся."""
    with sock_dir() as dd:
        path = os.path.join(dd, "s")
        lsock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        lsock.bind(path)
        lsock.listen(1)

        def slam():
            conn, _ = lsock.accept()
            conn.close()

        t = threading.Thread(target=slam, daemon=True)
        t.start()
        c = SyncClient(path, part="bot", via="agent")
        try:
            with pytest.raises(RemoteError) as ei:
                await asyncio.to_thread(c.call, "items.echo", {"n": 1}, actor=BOT_ACTOR, dl=2000)
            assert (ei.value.name, ei.value.data.get("why")) == ("unavailable", "connect"), ei.value
        finally:
            c.close()
            t.join(5)
            lsock.close()


async def test_missing_socket_is_connect():
    with sock_dir() as dd:
        c = SyncClient(os.path.join(dd, "none"), part="bot", via="agent")
        with pytest.raises(RemoteError) as ei:
            await asyncio.to_thread(c.call, "items.echo", {"n": 1}, actor=BOT_ACTOR)
        assert (ei.value.name, ei.value.data.get("why"), ei.value.via) == ("unavailable", "connect", "agent")
