"""_net.py — шов сети gw.reserve: сокеты зондов кворума, соединение гостевого канала, проба аплинка.

Модуль сам ни сокетов, ни `select` не трогает — только через `Net` (аргумент сборки `net`). Исполнение по умолчанию —
`Real` над стороной хоста: сокет зонда в пространстве зондов и сокет через интерфейс аплинка открывает служба хоста
(`net.socket`), соединение гостевого канала — процесс агента сам (TCP внутри линка к резерву, пространство хоста).
Все ожидания — сроками ввода-вывода, а не часами: модуль не спит.
"""
from __future__ import annotations

import logging
import select
import socket
import struct
import threading
import time
from typing import Callable, Final, Protocol, Sequence

from awgbot.agent.gw.reserve._host import Host
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire import envelope
from awgbot.proto.types import Addr4, IfName

log = logging.getLogger("awgbot.agent.gw.reserve")

POLL_S: Final = 1.0                     # ожидание без срока — шагами: закрытие видно не позже шага
UNBOUND_SAY_EVERY_S: Final = 600        # «проба без привязки» — в журнал не чаще, на интерфейс
_CHUNK: Final = 65536


class TooLong(Exception):
    """Строка длиннее предела — сессия закрывается."""


class Datagram(Protocol):
    """Сокет зонда кворума."""

    def send(self, data: bytes, to: tuple[str, int]) -> None:
        """Отправить датаграмму; отказ — `OSError`."""
        ...

    def recv(self) -> bytes | None:
        """Принятая датаграмма без ожидания; нет — `None`."""
        ...

    def close(self) -> None: ...


class Stream(Protocol):
    """Соединение гостевого канала: строки конверта GL1 в обе стороны."""

    def readline(self, limit: int, timeout_s: float) -> bytes | None:
        """Следующая строка с переводом строки; `b""` — соединение кончилось; `None` — за срок строки нет; длиннее
        `limit` — `TooLong`."""
        ...

    def write(self, data: bytes, timeout_s: float) -> bool:
        """Записать всё; `False` — соединение кончилось или не приняло за срок."""
        ...

    def close(self) -> None: ...


class Net(Protocol):
    def probe(self, addr: Addr4) -> Datagram:
        """Сокет зонда на своём адресе зонда. Отказ — `OSError` либо `HostRefused` (слово errno — в `detail`)."""
        ...

    def wait(self, socks: Sequence[Datagram], timeout_s: float) -> list[Datagram]:
        """Сокеты, где есть что читать, за срок; нет сокетов — пусто сразу по сроку."""
        ...

    def dial(self, host: str, port: int, timeout_s: float) -> Stream:
        """Соединение со стороной зоны резерва; отказ — `OSError`."""
        ...

    def uplink_dns(self, iface: IfName, resolver: str, timeout_s: float) -> bool:
        """Один DNS-запрос (A «.») к резолверу через интерфейс аплинка; любой ответ своим номером — жизнь."""
        ...

    def resolve4(self, host: str, timeout_s: float) -> str:
        """Первый IPv4 имени системным резолвером; не разрешилось за срок — пусто."""
        ...


class _Dgram:
    def __init__(self, sock: socket.socket) -> None:
        self.sock: Final = sock
        sock.setblocking(False)

    def send(self, data: bytes, to: tuple[str, int]) -> None:
        self.sock.sendto(data, (str(to[0]), int(to[1])))

    def recv(self) -> bytes | None:
        try:
            return self.sock.recv(_CHUNK)
        except (BlockingIOError, InterruptedError):
            return None

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class SockStream:
    """`Stream` над соединённым сокетом: неблокирующий сокет, ожидания — `select`."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock: Final = sock
        self._buf = bytearray()
        self._closed = threading.Event()
        self._wlock: Final = threading.Lock()
        sock.setblocking(False)

    def readline(self, limit: int, timeout_s: float) -> bytes | None:
        left = float(timeout_s)
        while True:
            nl = self._buf.find(b"\n")
            if nl >= 0:
                line = bytes(self._buf[:nl + 1])
                del self._buf[:nl + 1]
                if len(line) > limit:
                    raise TooLong()
                return line
            if len(self._buf) > limit:
                raise TooLong()
            if self._closed.is_set():
                return b""
            step = min(POLL_S, max(left, 0.0))
            try:
                ready, _, _ = select.select([self._sock], [], [], step)
            except (OSError, ValueError):
                return b""
            if not ready:
                left -= step
                if left <= 0:
                    return None
                continue
            try:
                got = self._sock.recv(_CHUNK)
            except BlockingIOError:
                continue
            except OSError:
                return b""
            if not got:
                return b""
            self._buf += got

    def write(self, data: bytes, timeout_s: float) -> bool:
        with self._wlock:
            view = memoryview(data)
            left = float(timeout_s)
            while view:
                if self._closed.is_set():
                    return False
                step = min(POLL_S, left)
                try:
                    _, ready, _ = select.select([], [self._sock], [], step)
                except (OSError, ValueError):
                    return False
                if not ready:
                    left -= step
                    if left <= 0:
                        return False
                    continue
                try:
                    sent = self._sock.send(view)
                except BlockingIOError:
                    continue
                except OSError:
                    return False
                view = view[sent:]
            return True

    def close(self) -> None:
        if self._closed.is_set():
            return
        self._closed.set()
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass


class Real:
    """`Net` по умолчанию над стороной хоста."""

    def __init__(self, host: Host, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._host: Final = host
        self._mono: Final = monotonic
        self._unbound_said: dict[str, float] = {}

    def probe(self, addr: Addr4) -> Datagram:
        fd = self._host.probe_socket(addr)
        try:
            return _Dgram(socket.socket(fileno=int(fd)))
        except OSError:
            _close_fd(int(fd))
            raise

    def wait(self, socks: Sequence[Datagram], timeout_s: float) -> list[Datagram]:
        real = [s for s in socks if isinstance(s, _Dgram)]
        if not real:
            if timeout_s > 0:
                select.select([], [], [], timeout_s)          # сокетов ещё нет — шаг ожидания, а не холостой круг
            return []
        try:
            ready, _, _ = select.select([s.sock for s in real], [], [], timeout_s)
        except (OSError, ValueError):
            return []
        return [s for s in real if s.sock in ready]

    def dial(self, host: str, port: int, timeout_s: float) -> Stream:
        sock = socket.create_connection((host, int(port)), timeout=timeout_s)
        envelope.tcp_keepalive(sock)
        return SockStream(sock)

    def uplink_dns(self, iface: IfName, resolver: str, timeout_s: float) -> bool:
        qid = int(time.time()) & 0xFFFF
        msg = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0) + b"\x00" + struct.pack(">HH", 2, 1)
        try:
            s = socket.socket(fileno=int(self._host.uplink_socket(iface)))
        except (HostRefused, OSError) as e:
            # отказ службы хоста пробу не отменяет: запрос уходит без привязки к интерфейсу, причина — в журнал
            now = self._mono()
            if now - self._unbound_said.get(str(iface), -UNBOUND_SAY_EVERY_S) >= UNBOUND_SAY_EVERY_S:
                self._unbound_said[str(iface)] = now
                log.info("обход: проба аплинка %s — без привязки к интерфейсу: %s", iface, e)
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.settimeout(timeout_s)
            s.sendto(msg, (resolver, 53))
            data, _ = s.recvfrom(512)
            return len(data) >= 12 and data[:2] == msg[:2]
        except OSError:
            return False
        finally:
            s.close()

    def resolve4(self, host: str, timeout_s: float) -> str:
        got: list[str] = []

        def ask() -> None:
            try:
                infos = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)
            except (OSError, UnicodeError):
                return
            got.extend(str(i[4][0]) for i in infos)

        # системный резолвер срока не знает: ждём его не дольше потолка, поток досидит сам
        t = threading.Thread(target=ask, name="gw-reserve-resolve", daemon=True)
        t.start()
        t.join(timeout_s)
        return got[0] if got else ""


def _close_fd(fd: int) -> None:
    import os
    try:
        os.close(fd)
    except OSError:
        pass


__all__ = ["Datagram", "Net", "POLL_S", "Real", "SockStream", "Stream", "TooLong"]
