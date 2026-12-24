"""transport.py — шов транспорта слушателя канала: откуда слушатель берёт соединения и как читает и пишет строки.

Слушатель (`server.py`) знает только эти протоколы: `Transport.listen(addr, port)` — слушать адрес линка на порту
канала, `Listener.accept(timeout_s)` — следующее соединение, `Conn` — строки конверта GL1 в обе стороны. Исполнение
по умолчанию — `Tcp`: TCP-сокет на адресе своего линка, порт выше 1024, пространство хоста (сокет такого слушателя
процесс агента открывает сам — это не назначение службы хоста). Тесты подставляют свой транспорт сборкой части
(`channel.Part(ctx, transport=…)`, в сборке модуля — аргумент `transport`): соединение — `wire.sockconn.SockConn`
над любым соединённым сокетом (например, одной стороной `socket.socketpair()`), вторая сторона — у теста.

Все ожидания — `select` без шага: слушатель не спит и в простое не просыпается. Соединение — `wire.sockconn.SockConn`
(срок чтения строки — по монотонным часам соединения, закрытие из другого потока будит читающий поток сразу). Так же
закрывается слушатель: побудка (`wire.sockconn.Wake`) будит поток приёма, адрес свободен для нового слушателя сразу
после `close`, даже пока поток приёма ещё в `select`.
"""
from __future__ import annotations

import errno
import select
import socket
import time
from typing import Final, Protocol

from awgbot.agent.wire import envelope
from awgbot.agent.wire.sockconn import SockConn, Wake

BACKLOG: Final = 16                     # очередь соединений слушателя на адресе линка


class Conn(Protocol):
    """Одно соединение слушателя. `local` — адрес, на который пришёл шлюз (адрес сервера в /30 линка); `peer` —
    адрес шлюза."""
    local: str
    peer: str

    def readline(self, limit: int, timeout_s: float | None) -> bytes | None:
        """Следующая строка с переводом строки. `b""` — соединение кончилось; `None` — за `timeout_s` строки нет
        (`None` в сроке — ждать до строки или конца); длиннее `limit` — `wire.sockconn.TooLong`."""
        ...

    def write(self, data: bytes, timeout_s: float) -> bool:
        """Записать всё; `False` — соединение кончилось или не приняло за срок."""
        ...

    def close(self) -> None:
        """Закрыть (идемпотентно); читающий поток видит конец."""
        ...


class Listener(Protocol):
    def accept(self, timeout_s: float | None) -> Conn | None:
        """Следующее соединение; `None` — за срок никого или слушатель закрыт (`None` в сроке — ждать до соединения
        или закрытия)."""
        ...

    def close(self) -> None:
        """Закрыть (идемпотентно); поток в `accept` получает `None` сразу."""
        ...


class Transport(Protocol):
    def listen(self, addr: str, port: int) -> Listener:
        """Слушать `addr:port`; адрес не поднят или порт занят — `OSError`."""
        ...


class _TcpListener:
    def __init__(self, sock: socket.socket) -> None:
        self._sock: Final = sock
        self._wake: Final = Wake()

    def accept(self, timeout_s: float | None) -> Conn | None:
        with self._wake.held() as wake:
            if wake is None:
                return None
            try:
                ready, _, _ = select.select([self._sock, wake], [], [], timeout_s)
            except (OSError, ValueError):
                return None
        if self._wake.fired or self._sock not in ready:
            return None
        try:
            sock, peer = self._sock.accept()
        except (BlockingIOError, InterruptedError):
            return None
        except OSError as e:
            if e.errno in (errno.EBADF, errno.EINVAL) or self._wake.fired:
                return None
            raise
        try:
            local = sock.getsockname()
            envelope.tcp_keepalive(sock)
            return SockConn(sock, clock=time.monotonic, local=str(local[0]), peer=str(peer[0]))
        except OSError:
            sock.close()                                  # побудка соединения не создана — сокет не остаётся висеть
            raise

    def close(self) -> None:
        # Поток приёма будит побудка: `shutdown` будит `select` только на Linux. `shutdown` всё равно нужен: поток
        # приёма сидит в `select` по этому сокету, а ядро Linux держит файл сокета, пока `select` не вернётся, — один
        # `close` оставлял сокет в LISTEN, и новый слушатель на тот же адрес (слот сняли и сразу выдали снова)
        # получал `EADDRINUSE` до следующей сверки состава. `shutdown` снимает LISTEN сразу, кто бы ни держал файл; на
        # macOS у слушающего сокета он отказывает (не соединён) — там адрес освобождает сам `close`.
        # Повторный вызов — ничего: `shutdown` берёт номер дескриптора, и второй вызов из другого потока мог бы
        # попасть в тот же номер, уже отданный новому слушателю на этом адресе.
        if not self._wake.fire():
            return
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
            return _TcpListener(sock)
        except OSError:
            sock.close()
            raise


__all__ = ["BACKLOG", "Conn", "Listener", "Tcp", "Transport"]
