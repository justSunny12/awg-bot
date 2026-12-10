"""transport.py — шов транспорта канала шлюза: как клиент открывает соединение и как читает и пишет строки.

Клиент (`client.py`) знает только эти протоколы: `Transport.connect(addr, port, timeout_s)` — соединение с сервером
по адресу второй стороны /30 линка, `Conn` — строки конверта GL1 в обе стороны. Исполнение по умолчанию — `Tcp`:
TCP-сокет из процесса агента (соединение открывает только шлюз: слушающего сокета на шлюзе нет, механика работает
за любым NAT; ответы сервера входят в туннель по `ct state established` — нового правила файервола не нужно), TCP
keepalive ядра на сокете. Полуоткрытую обычную сессию после жёсткого отказа сервера раньше закрывает проба такта
`watch`; сессию сопряжения проба не меряет, а своего срока у неё на шлюзе нет — без keepalive она висела бы днями. Тесты
подставляют свой транспорт сборкой (`build(…, transport=…)`): соединение — `SockConn` над любым соединённым сокетом
либо соединение в памяти; вторая сторона — у теста.

Все ожидания — сроками ввода-вывода (`select`), а не часами: клиент не спит. Закрытие соединения из другого потока
(`close`) будит читающий поток сразу: сокет сначала `shutdown`, потом `close`; читающий видит конец.
"""
from __future__ import annotations

import select
import socket
import threading
from typing import Final, Protocol

from awgbot.agent.wire import envelope

POLL_S: Final = 1.0                     # ожидание без срока — шагами: закрытие видно не позже шага
_CHUNK: Final = 65536


class TooLong(Exception):
    """Строка длиннее предела — дальше читать нечего: сессия закрывается."""


class Conn(Protocol):
    """Одно соединение с сервером."""

    def readline(self, limit: int, timeout_s: float | None) -> bytes | None:
        """Следующая строка с переводом строки. `b""` — соединение кончилось (в том числе закрыто `close`); `None` —
        за `timeout_s` строки нет (`None` в сроке — ждать до строки или конца); длиннее `limit` — `TooLong`."""
        ...

    def write(self, data: bytes, timeout_s: float) -> bool:
        """Записать всё; `False` — соединение кончилось или не приняло за срок."""
        ...

    def close(self) -> None:
        """Закрыть (идемпотентно); читающий поток видит конец."""
        ...


class Transport(Protocol):
    def connect(self, addr: str, port: int, timeout_s: float) -> Conn:
        """Соединиться с `addr:port` не дольше `timeout_s`; не вышло — `OSError`."""
        ...


class SockConn:
    """`Conn` над соединённым сокетом: неблокирующий сокет, ожидания — `select`."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock: Final = sock
        self._buf = bytearray()
        self._closed = threading.Event()
        self._wlock: Final = threading.Lock()
        sock.setblocking(False)

    def readline(self, limit: int, timeout_s: float | None) -> bytes | None:
        left = timeout_s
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
            step = POLL_S if left is None else min(POLL_S, max(left, 0.0))
            try:
                ready, _, _ = select.select([self._sock], [], [], step)
            except (OSError, ValueError):
                return b""
            if not ready:
                if left is not None:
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


class Tcp:
    """Транспорт по умолчанию: TCP из процесса агента, IPv4, срок соединения — аргументом."""

    def connect(self, addr: str, port: int, timeout_s: float) -> Conn:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.settimeout(float(timeout_s))
            sock.connect((addr, int(port)))
        except OSError:
            sock.close()
            raise
        envelope.tcp_keepalive(sock)
        return SockConn(sock)


__all__ = ["Conn", "POLL_S", "SockConn", "Tcp", "TooLong", "Transport"]
