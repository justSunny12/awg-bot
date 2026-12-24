"""transport.py — шов транспорта канала шлюза: как клиент открывает соединение и как читает и пишет строки.

Клиент (`client.py`) знает только эти протоколы: `Transport.connect(addr, port, timeout_s)` — соединение с сервером
по адресу второй стороны /30 линка, `Conn` — строки конверта GL1 в обе стороны. Исполнение по умолчанию — `Tcp`:
TCP-сокет из процесса агента (соединение открывает только шлюз: слушающего сокета на шлюзе нет, механика работает
за любым NAT; ответы сервера входят в туннель по `ct state established` — нового правила файервола не нужно), TCP
keepalive ядра на сокете. Полуоткрытую обычную сессию после жёсткого отказа сервера раньше закрывает проба такта
`watch`; сессию сопряжения проба не меряет, а своего срока у неё на шлюзе нет — без keepalive она висела бы днями. Тесты
подставляют свой транспорт сборкой (`build(…, transport=…)`): соединение — `wire.sockconn.SockConn` над любым
соединённым сокетом либо соединение в памяти; вторая сторона — у теста.

Соединение — `wire.sockconn.SockConn`, то же, что у слушателя сервера: ожидания — `select` без шага (клиент не спит
и в простое не просыпается), срок чтения строки — по монотонным часам соединения, закрытие из другого потока
(`close`) будит читающий поток сразу; читающий видит конец.
"""
from __future__ import annotations

import socket
import time
from typing import Protocol

from awgbot.agent.wire import envelope
from awgbot.agent.wire.sockconn import SockConn


class Conn(Protocol):
    """Одно соединение с сервером."""

    def readline(self, limit: int, timeout_s: float | None) -> bytes | None:
        """Следующая строка с переводом строки. `b""` — соединение кончилось (в том числе закрыто `close`); `None` —
        за `timeout_s` строки нет (`None` в сроке — ждать до строки или конца); длиннее `limit` —
        `wire.sockconn.TooLong`."""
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


class Tcp:
    """Транспорт по умолчанию: TCP из процесса агента, IPv4, срок соединения — аргументом."""

    def connect(self, addr: str, port: int, timeout_s: float) -> Conn:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.settimeout(float(timeout_s))
            sock.connect((addr, int(port)))
            envelope.tcp_keepalive(sock)
            return SockConn(sock, clock=time.monotonic)
        except OSError:
            sock.close()
            raise


__all__ = ["Conn", "Tcp", "Transport"]
