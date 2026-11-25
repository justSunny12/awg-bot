"""dgram.py — шов датаграмм кворума над сокетом UDP, который открыла служба хоста.

Один объект — один сокет. Сокет меняют (`adopt`, `close`) из другого потока, пока свой поток ждёт датаграмму: ожидание
идёт шагами и на каждом шаге берёт нынешний сокет, поэтому смена видна не позже шага. Датаграмма длиннее потолка пробы
отдаётся как есть — её отвергает разбор пробы по длине, а обрезанная до потолка сошла бы за годную.
"""
from __future__ import annotations

import os
import select
import socket
import threading
from typing import Final

from awgbot.agent.wire.quorum.probe import MAX_DGRAM
from awgbot.proto.types import Addr4, Fd, IfName, Port

_STEP_S: Final = 1.0                     # шаг ожидания: смена сокета из другого потока видна не позже


def _pause(seconds: float) -> None:
    if seconds > 0:
        select.select([], [], [], seconds)


class HostDgram:
    """`quorum.api.Dgram`: неблокирующий сокет из дескриптора службы хоста."""

    def __init__(self) -> None:
        self._lock: Final = threading.Lock()             # смена сокета; ожидание и чтение — вне замка
        self._sock: socket.socket | None = None

    def _current(self) -> socket.socket | None:
        with self._lock:
            return self._sock

    def adopt(self, fd: Fd) -> None:
        try:
            sock = socket.socket(fileno=int(fd))
        except (OSError, ValueError) as e:
            try:
                os.close(int(fd))                        # дескриптор отдан нам целиком: не закрыть — утечка
            except OSError:
                pass
            if isinstance(e, ValueError):
                # номер, который не дескриптор (отрицательный): вызывающему обещан один вид отказа
                raise OSError(str(e)) from None
            raise
        try:
            sock.setblocking(False)
        except OSError:
            sock.close()
            raise
        with self._lock:
            old, self._sock = self._sock, sock
        _shut(old)

    def send(self, data: bytes, to: tuple[Addr4, Port]) -> bool:
        if len(data) > MAX_DGRAM:
            raise ValueError("dgram")
        sock = self._current()
        if sock is None:
            return False
        try:
            sock.sendto(data, (str(to[0]), int(to[1])))
        except OSError:
            return False
        return True

    def recv(self, timeout: float) -> tuple[bytes, tuple[Addr4, Port]] | None:
        left = max(0.0, float(timeout))
        while True:
            step = min(left, _STEP_S)
            sock = self._current()
            ready = False
            if sock is not None:
                try:
                    ready = bool(select.select([sock], [], [], step)[0])
                except (OSError, ValueError):
                    sock = None                          # закрыт под рукой: шаг дожидается, как без сокета
            if sock is None:
                _pause(step)
            elif ready:
                try:
                    data, src = sock.recvfrom(MAX_DGRAM + 1)
                except (OSError, ValueError):
                    return None
                return data, (Addr4(str(src[0])), Port(int(src[1])))
            left -= step
            if left <= 0:
                return None

    def close(self) -> None:
        with self._lock:
            old, self._sock = self._sock, None
        _shut(old)


def _shut(sock: socket.socket | None) -> None:
    if sock is None:
        return
    try:
        sock.close()
    except OSError:
        pass


def ifindex(name: IfName) -> int:
    """Индекс интерфейса в ядре системы (`sock_model.IfIndex`); интерфейса нет — 0. Сокет ответчика привязан к
    интерфейсу по индексу: пересозданный интерфейс получает новый, и прежний сокет проб не слышит."""
    try:
        return int(socket.if_nametoindex(str(name)))
    except (OSError, ValueError):
        return 0


__all__ = ["HostDgram", "ifindex"]
