"""transport.py — шов транспорта слушателя канала: откуда слушатель берёт соединения и как читает и пишет строки.

Слушатель (`server.py`) знает только эти протоколы: `Transport.listen(addr, port)` — слушать адрес линка на порту
канала, `Listener.accept(timeout_s)` — следующее соединение, `Conn` — строки конверта GL1 в обе стороны. Исполнение
по умолчанию — `Tcp`: TCP-сокет на адресе своего линка, порт выше 1024, пространство хоста (сокет такого слушателя
процесс агента открывает сам — это не назначение службы хоста). Тесты подставляют свой транспорт сборкой части
(`channel.Part(ctx, transport=…)`, в сборке модуля — аргумент `transport`): соединение — `SockConn` над любым
соединённым сокетом (например, одной стороной `socket.socketpair()`), вторая сторона — у теста.

Все ожидания — сроками ввода-вывода (`select`): слушатель не спит; срок чтения строки сверяется с монотонными
часами соединения (`clock`, по умолчанию `time.monotonic`) на каждом шаге — и при данных, и без них. Закрытие соединения из другого
потока (`close`) будит читающий поток сразу: сокет сначала `shutdown`, потом `close`; читающий видит конец. Так же
закрывается слушатель: адрес свободен для нового слушателя сразу после `close`, даже пока поток приёма ещё в `select`.
"""
from __future__ import annotations

import errno
import select
import socket
import threading
import time
from typing import Callable, Final, Protocol

from awgbot.agent.wire import envelope

BACKLOG: Final = 16                     # очередь соединений слушателя на адресе линка
POLL_S: Final = 1.0                     # ожидание без срока — шагами: закрытие видно не позже шага
_CHUNK: Final = 65536


class TooLong(Exception):
    """Строка длиннее предела — дальше читать нечего: сессия закрывается."""


class Conn(Protocol):
    """Одно соединение слушателя. `local` — адрес, на который пришёл шлюз (адрес сервера в /30 линка); `peer` —
    адрес шлюза."""
    local: str
    peer: str

    def readline(self, limit: int, timeout_s: float | None) -> bytes | None:
        """Следующая строка с переводом строки. `b""` — соединение кончилось; `None` — за `timeout_s` строки нет
        (`None` в сроке — ждать до строки или конца); длиннее `limit` — `TooLong`."""
        ...

    def write(self, data: bytes, timeout_s: float) -> bool:
        """Записать всё; `False` — соединение кончилось или не приняло за срок."""
        ...

    def close(self) -> None:
        """Закрыть (идемпотентно); читающий поток видит конец."""
        ...


class Listener(Protocol):
    def accept(self, timeout_s: float) -> Conn | None:
        """Следующее соединение; `None` — за срок никого."""
        ...

    def close(self) -> None: ...


class Transport(Protocol):
    def listen(self, addr: str, port: int) -> Listener:
        """Слушать `addr:port`; адрес не поднят или порт занят — `OSError`."""
        ...


class SockConn:
    """`Conn` над соединённым сокетом: неблокирующий сокет, ожидания — `select`."""

    def __init__(self, sock: socket.socket, *, local: str, peer: str,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.local = local
        self.peer = peer
        self._clock: Final = clock
        self._sock: Final = sock
        self._buf = bytearray()
        self._closed = threading.Event()
        self._wlock: Final = threading.Lock()
        sock.setblocking(False)

    def readline(self, limit: int, timeout_s: float | None) -> bytes | None:
        # срок — по часам, а не по пустым ожиданиям: соединение, капающее по байту без перевода строки, иначе
        # жило бы до предела длины строки
        deadline = None if timeout_s is None else self._clock() + timeout_s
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
            left = None if deadline is None else deadline - self._clock()
            if left is not None and left <= 0:
                return None
            step = POLL_S if left is None else min(POLL_S, left)
            try:
                ready, _, _ = select.select([self._sock], [], [], step)
            except (OSError, ValueError):
                return b""
            if not ready:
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


class _TcpListener:
    def __init__(self, sock: socket.socket) -> None:
        self._sock: Final = sock
        self._closed = threading.Event()

    def accept(self, timeout_s: float) -> Conn | None:
        if self._closed.is_set():
            return None
        try:
            ready, _, _ = select.select([self._sock], [], [], timeout_s)
        except (OSError, ValueError):
            return None
        if not ready:
            return None
        try:
            sock, peer = self._sock.accept()
        except (BlockingIOError, InterruptedError):
            return None
        except OSError as e:
            if e.errno in (errno.EBADF, errno.EINVAL) or self._closed.is_set():
                return None
            raise
        local = sock.getsockname()
        envelope.tcp_keepalive(sock)
        return SockConn(sock, local=str(local[0]), peer=str(peer[0]))

    def close(self) -> None:
        # Сначала `shutdown`: поток приёма сидит в `select` по этому сокету, а ядро Linux держит файл сокета,
        # пока `select` не вернётся (до шага приёма), — один `close` оставлял сокет в LISTEN, и новый слушатель на
        # тот же адрес (слот сняли и сразу выдали снова) получал `EADDRINUSE` до следующей сверки состава.
        # `shutdown` снимает LISTEN сразу, кто бы ни держал файл, и будит `select`; на macOS у слушающего сокета он
        # отказывает (не соединён) — там адрес освобождает сам `close`.
        # Повторный вызов — ничего: `shutdown` берёт номер дескриптора, и второй вызов из другого потока мог бы
        # попасть в тот же номер, уже отданный новому слушателю на этом адресе.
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


class Tcp:
    """Транспорт по умолчанию: TCP на адресе своего линка. По слушателю на адрес — лежащий линк одного слота не
    оставляет без канала другие (привязка списка адресов — «всё или ничего»)."""

    def listen(self, addr: str, port: int) -> Listener:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            # принятые прежним слушателем соединения (живые и в TIME_WAIT после закрытия сессий) держат адрес:порт;
            # без опции новый слушатель на тот же адрес не встал бы, пока они не уйдут (как asyncio-сервер 4.2.0)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((addr, int(port)))
            sock.listen(BACKLOG)
            sock.setblocking(False)
        except OSError:
            sock.close()
            raise
        return _TcpListener(sock)


__all__ = ["BACKLOG", "Conn", "Listener", "POLL_S", "SockConn", "Tcp", "TooLong", "Transport"]
