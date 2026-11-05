"""local.py — локальный сокет: Unix stream, одна строка JSON на сообщение.

Сервер принимает соединения и по правам подключившегося (со слов ядра)
выдаёт класс клиента; без класса соединение закрывается. Клиентов два:
асинхронный `connect_unix` (симметричное соединение — бот и каналы) и
синхронный `SyncClient` (код агента к core, команды терминала).
"""
from __future__ import annotations

import asyncio
import itertools
import logging
import os
import socket
import stat
import threading
from typing import Any, Awaitable, Callable, Final, Mapping, Sequence

from awgbot.common import log as reqlog
from awgbot.common import timeouts
from awgbot.proto import frame, hello
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import MAX_FDS, MAX_LINE, Meta, Request, Response
from awgbot.proto.transport.base import Peer, Result
from awgbot.proto.transport.fds import Cred, close_all, peer_cred

log = logging.getLogger("awgbot.proto")

_CHUNK: Final = 65536


class SockLink:
    """Строки и дескрипторы поверх неблокирующего Unix-сокета."""

    def __init__(self, sock: socket.socket) -> None:
        sock.setblocking(False)
        self._sock: Final = sock
        self._loop: Final = asyncio.get_running_loop()
        self._buf = bytearray()
        self._fds: list[int] = []
        self._wlock: Final = asyncio.Lock()
        self._waiters: set[asyncio.Future[None]] = set()
        self._closed = False

    async def _ready(self, write: bool) -> None:
        waiter: asyncio.Future[None] = self._loop.create_future()
        self._waiters.add(waiter)
        fd = self._sock.fileno()
        add, remove = ((self._loop.add_writer, self._loop.remove_writer) if write
                       else (self._loop.add_reader, self._loop.remove_reader))

        def wake() -> None:
            if not waiter.done():
                waiter.set_result(None)

        add(fd, wake)
        try:
            await waiter
        finally:
            self._waiters.discard(waiter)
            if not self._closed:
                remove(fd)

    async def read(self) -> bytes | None:
        while True:
            cut = self._buf.find(b"\n")
            if cut >= 0:
                line = bytes(self._buf[:cut])
                del self._buf[:cut + 1]
                return line
            if len(self._buf) > MAX_LINE:
                raise ApiError("limit", {"why": "строка длиннее потолка", "max": MAX_LINE})
            if self._closed:
                return None
            try:
                data, fds, _flags, _addr = socket.recv_fds(self._sock, _CHUNK, MAX_FDS)
            except (BlockingIOError, InterruptedError):
                await self._ready(write=False)
                continue
            self._fds.extend(fds)
            if len(self._fds) > 2 * MAX_FDS:                     # дескрипторы шлют, а сообщения их не заявляют
                raise ApiError("limit", {"why": "дескрипторов больше потолка", "max": MAX_FDS})
            if not data:
                return None
            self._buf += data

    def take_fds(self, n: int) -> list[int]:
        if n > len(self._fds):
            raise ApiError("frame", {"why": "дескрипторов меньше заявленного"})
        taken, self._fds = self._fds[:n], self._fds[n:]
        return taken

    async def write(self, line: bytes, fds: Sequence[int] = ()) -> None:
        async with self._wlock:
            if self._closed:
                raise OSError("сокет закрыт")
            view = memoryview(line)
            if fds:
                while True:                                      # дескрипторы едут с первым байтом строки
                    if self._closed:
                        raise OSError("сокет закрыт")
                    try:
                        sent = socket.send_fds(self._sock, [view], list(fds))
                        break
                    except (BlockingIOError, InterruptedError):
                        await self._ready(write=True)
                view = view[sent:]
            if view:
                await self._loop.sock_sendall(self._sock, view)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        close_all(self._fds)
        self._fds = []
        try:
            fd = self._sock.fileno()
            if fd >= 0:
                self._loop.remove_reader(fd)
                self._loop.remove_writer(fd)
        except (OSError, RuntimeError):
            pass
        self._sock.close()
        for waiter in list(self._waiters):                       # чтение и запись, ждавшие сокет, видят закрытие
            if not waiter.done():
                waiter.set_result(None)


Classify = Callable[[Cred], str | None]


class UnixServer:
    """Слушатель локального сокета: соединение — класс клиента — `Peer`."""

    def __init__(self, path: str, dispatcher: Dispatcher, *, part: str, classify: Classify,
                 mode: int = 0o660, on_peer: Callable[[Peer], Awaitable[None]] | None = None) -> None:
        self._path: Final = path
        self._dispatcher: Final = dispatcher
        self._part: Final = part
        self._classify: Final = classify
        self._mode: Final = mode
        self._on_peer: Final = on_peer
        self._sock: socket.socket | None = None
        self._accept: asyncio.Task[None] | None = None
        self._peers: dict[Peer, asyncio.Task[None]] = {}

    async def start(self) -> None:
        try:
            if stat.S_ISSOCK(os.lstat(self._path).st_mode):
                probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                probe.settimeout(timeouts.LOCAL_CONNECT)
                try:
                    probe.connect(self._path)
                except OSError:
                    os.unlink(self._path)                        # сокет прежнего процесса: никто не слушает
                else:
                    raise OSError(f"сокет {self._path} занят живым процессом")
                finally:
                    probe.close()
        except FileNotFoundError:
            pass
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)                                    # до chmod сокет не открыт никому, кроме владельца
        try:
            sock.bind(self._path)
        finally:
            os.umask(old)
        os.chmod(self._path, self._mode)
        sock.listen(64)
        sock.setblocking(False)
        self._sock = sock
        self._accept = asyncio.ensure_future(self._accept_loop(sock))

    async def _accept_loop(self, sock: socket.socket) -> None:
        loop = asyncio.get_running_loop()
        while True:
            try:
                conn, _ = await loop.sock_accept(sock)
            except OSError:
                return
            cred = peer_cred(conn)
            client = self._classify(cred) if cred is not None else None
            if client is None:
                log.warning("локальный сокет %s: соединение без класса клиента (%s) — закрыто", self._path, cred)
                conn.close()
                continue
            peer = Peer(SockLink(conn), part=self._part, dispatcher=self._dispatcher, session=Session(client))
            task: asyncio.Task[None] = asyncio.ensure_future(self._run(peer))
            self._peers[peer] = task

    async def _run(self, peer: Peer) -> None:
        try:
            if self._on_peer is not None:
                await self._on_peer(peer)
            await peer.serve()
        finally:
            self._peers.pop(peer, None)
            await peer.aclose()

    @property
    def peers(self) -> tuple[Peer, ...]:
        return tuple(self._peers)

    async def close(self) -> None:
        if self._accept is not None:
            self._accept.cancel()
            await asyncio.gather(self._accept, return_exceptions=True)
        if self._sock is not None:
            self._sock.close()
        for peer, task in list(self._peers.items()):
            await peer.aclose()
            task.cancel()
        if self._peers:
            await asyncio.gather(*self._peers.values(), return_exceptions=True)
        try:
            os.unlink(self._path)
        except OSError:
            pass


async def connect_unix(path: str, *, part: str, dispatcher: Dispatcher | None = None,
                       client: str = "server") -> tuple[Peer, asyncio.Task[None]]:
    """Асинхронный клиент: соединение и задача его чтения. Привет — за вызывающим
    (`await peer.hello()`). `dispatcher` — свои операции, которые вправе звать
    сервер; `client` — каким классом сервер будет для них."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.setblocking(False)
    try:
        await asyncio.wait_for(asyncio.get_running_loop().sock_connect(sock, path), timeouts.LOCAL_CONNECT)
    except (OSError, asyncio.TimeoutError) as e:
        sock.close()
        raise ApiError("unavailable", {"why": str(e)[:200] or "нет соединения"}) from None
    peer = Peer(SockLink(sock), part=part, dispatcher=dispatcher, session=Session(client))
    return peer, asyncio.ensure_future(peer.serve())


class SyncClient:
    """Синхронный клиент локального сокета: один вызов за раз, соединение и
    привет — при первом вызове и заново после обрыва."""

    def __init__(self, path: str, *, part: str, role: str = "", adapter: str = "") -> None:
        self._path: Final = path
        self._part: Final = part
        self._role: Final = role
        self._adapter: Final = adapter
        self._lock: Final = threading.Lock()
        self._ids: Final = itertools.count(1)
        self._sock: socket.socket | None = None
        self._buf = bytearray()
        self._fds: list[int] = []
        self.welcome: hello.Welcome | None = None

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        with self._lock:
            if self._sock is None:
                self._connect()
            try:
                return self._exchange(method, params, actor, idem, dl, fds)
            except (OSError, EOFError) as e:
                self._drop()
                name = "timeout" if isinstance(e, TimeoutError) else "unavailable"
                raise ApiError(name, {"op": method, "why": str(e)[:200]}) from None
            except ApiError as e:
                if e.name in ("frame", "parse", "limit") and not e.data.get("remote"):
                    self._drop()
                raise

    def _connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeouts.LOCAL_CONNECT)
        try:
            sock.connect(self._path)
        except OSError as e:
            sock.close()
            raise ApiError("unavailable", {"why": str(e)[:200]}) from None
        self._sock, self._buf, self._fds = sock, bytearray(), []
        try:
            wire, _ = self._exchange("hello", hello.request_params(self._part, role=self._role, adapter=self._adapter),
                                     None, None, int(timeouts.LOCAL_HELLO * 1000), ())
        except (OSError, EOFError) as e:
            self._drop()
            raise ApiError("unavailable", {"why": str(e)[:200]}) from None
        except ApiError:
            self._drop()
            raise
        self.welcome = hello.welcome_of(wire)

    def _exchange(self, method: str, params: Mapping[str, Any] | None, actor: str | None, idem: str | None,
                  dl: int | None, fds: Sequence[int]) -> Result:
        sock = self._sock
        assert sock is not None
        ident = next(self._ids)
        limit = timeouts.call_ms(dl)
        meta = Meta(actor, idem, limit, reqlog.origin(self._part, ident), len(fds))
        line = frame.dump(Request(method, dict(params or {}), meta, ident).to_wire())
        sock.settimeout(limit / 1000 + 1.0)
        if fds:
            sent = socket.send_fds(sock, [line], list(fds))
            sock.sendall(line[sent:])
        else:
            sock.sendall(line)
        while True:
            msg = frame.parse(self._line(sock))
            if isinstance(msg, Response) and msg.id == ident:
                got, self._fds = self._fds[:msg.fds], self._fds[msg.fds:]
                if len(got) != msg.fds:
                    close_all(got)
                    raise ApiError("frame", {"why": "дескрипторов меньше заявленного"})
                if msg.error is not None:
                    close_all(got)
                    raise ApiError(msg.error.name, {**msg.error.data, "remote": True}) \
                        if msg.error.name in ("frame", "parse", "limit") else msg.error
                return msg.result, got
            if isinstance(msg, Response) and msg.id is None and msg.error is not None:
                raise ApiError(msg.error.name, {**msg.error.data, "remote": True})
            # чужое (извещение, ответ на брошенный вызов) синхронный клиент пропускает

    def _line(self, sock: socket.socket) -> bytes:
        while True:
            cut = self._buf.find(b"\n")
            if cut >= 0:
                line = bytes(self._buf[:cut])
                del self._buf[:cut + 1]
                return line
            if len(self._buf) > MAX_LINE:
                raise ApiError("limit", {"why": "строка длиннее потолка", "max": MAX_LINE})
            data, fds, _flags, _addr = socket.recv_fds(sock, _CHUNK, MAX_FDS)
            self._fds.extend(fds)
            if not data:
                raise EOFError("сосед закрыл соединение")
            self._buf += data

    def _drop(self) -> None:
        close_all(self._fds)
        self._fds = []
        if self._sock is not None:
            self._sock.close()
        self._sock = None

    def close(self) -> None:
        with self._lock:
            self._drop()
