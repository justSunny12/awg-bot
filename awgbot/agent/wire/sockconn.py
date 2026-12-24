"""sockconn.py — строки конверта GL1 над соединённым сокетом: одно соединение канала сервер ↔ шлюз с обеих сторон.

`SockConn` — исполнение соединения обоих швов транспорта канала (`slots/channel/transport.py` у слушателя сервера,
`gw/channel/transport.py` у клиента шлюза): неблокирующий сокет, ожидания — `select` без шага. Срок чтения строки
сверяется с монотонными часами соединения (`clock` — даёт хозяин соединения: провод часов не читает) на каждом проходе — и при данных,
и без них: соединение, капающее по байту без перевода строки, иначе жило бы до предела длины строки.

Закрытие из другого потока (`close`) будит ждущий поток сразу побудкой `Wake`, а не к следующему шагу: шагов у
ожиданий нет — простаивающее соединение процесс не будит.
"""
from __future__ import annotations

import contextlib
import select
import socket
import threading
from typing import Callable, Final, Iterator

_CHUNK: Final = 65536


class TooLong(Exception):
    """Строка длиннее предела — дальше читать нечего: сессия закрывается."""


def _close(sock: socket.socket) -> None:
    try:
        sock.close()
    except OSError:
        pass


class Wake:
    """Побудка ожиданий `select` хозяина (соединения, слушателя) из другого потока.

    Читающая сторона пары сокетов стоит в каждом ожидании рядом с сокетом хозяина; `fire` закрывает пишущую сторону —
    читающая становится готовой (конец потока) и остаётся такой до своего закрытия. Так будит на любой системе и при
    любом состоянии сокета хозяина: `shutdown` будит `select` на Linux, но не у слушающего сокета на macOS и не у
    сокета, который уже не соединён.

    Читающая сторона закрывается, когда хозяин закрыт и в ожидании никого нет (последним вышедшим из ожидания или
    самим `fire`): номер, на котором другой поток стоит в `select`, закрывать нельзя — ядро при перепроверке
    пропускает закрытый номер (или видит под ним чужой сокет, получивший тот же номер), и ожидание осталось бы без
    побудки. Пара не переживает хозяина: после `fire` и выхода ждущих оба её сокета закрыты."""

    def __init__(self) -> None:
        self._r, self._w = socket.socketpair()
        self._lock: Final = threading.Lock()
        self._inside = 0
        self._fired = False

    @property
    def fired(self) -> bool:
        return self._fired

    @contextlib.contextmanager
    def held(self) -> Iterator[socket.socket | None]:
        """Читающая сторона пары на время одного ожидания; `None` — хозяин уже закрыт, ждать нечего."""
        with self._lock:
            if self._fired:
                r = None
            else:
                self._inside += 1
                r = self._r
        try:
            yield r
        finally:
            if r is not None:
                with self._lock:
                    self._inside -= 1
                    last = self._fired and self._inside == 0
                if last:
                    _close(self._r)

    def fire(self) -> bool:
        """Разбудить ждущих и закрыть пару (читающую сторону — после выхода последнего ждущего). `True` — этим
        вызовом: хозяин закрывается один раз, кто бы ни звал его закрытие."""
        with self._lock:
            if self._fired:
                return False
            self._fired = True
            idle = self._inside == 0
        _close(self._w)
        if idle:
            _close(self._r)
        return True


class SockConn:
    """Соединение над соединённым сокетом. `local` — адрес, на который пришло соединение, `peer` — адрес второй
    стороны (слушатель сервера их называет, клиент шлюза — нет)."""

    def __init__(self, sock: socket.socket, *, clock: Callable[[], float], local: str = "", peer: str = "") -> None:
        self.local = local
        self.peer = peer
        self._clock: Final = clock
        self._sock: Final = sock
        self._buf = bytearray()
        self._wake: Final = Wake()
        self._wlock: Final = threading.Lock()
        sock.setblocking(False)

    def readline(self, limit: int, timeout_s: float | None) -> bytes | None:
        """Следующая строка с переводом строки. `b""` — соединение кончилось (в том числе закрыто `close`); `None` —
        за `timeout_s` строки нет (`None` в сроке — ждать до строки или конца); длиннее `limit` — `TooLong`."""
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
            if self._wake.fired:
                return b""
            left = None if deadline is None else deadline - self._clock()
            if left is not None and left <= 0:
                return None
            with self._wake.held() as wake:
                if wake is None:
                    return b""                            # закрыто между проверкой и ожиданием
                try:
                    ready, _, _ = select.select([self._sock, wake], [], [], left)
                except (OSError, ValueError):
                    return b""
            if self._sock not in ready:                   # побудка закрытием или вышел срок — решает проверка выше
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
        """Записать всё; `False` — соединение кончилось или не приняло за срок. Срок — сумма ожиданий, в которых
        сокет не принял ничего."""
        with self._wlock:
            view = memoryview(data)
            left = float(timeout_s)
            while view:
                if self._wake.fired:
                    return False
                with self._wake.held() as wake:
                    if wake is None:
                        return False
                    try:
                        woke, ready, _ = select.select([wake], [self._sock], [], left)
                    except (OSError, ValueError):
                        return False
                if self._sock not in ready:
                    if woke:
                        continue                          # закрыто: решает проверка выше
                    return False
                try:
                    sent = self._sock.send(view)
                except BlockingIOError:
                    continue
                except OSError:
                    return False
                view = view[sent:]
            return True

    def close(self) -> None:
        """Закрыть (идемпотентно); ждущий поток видит конец сразу."""
        if not self._wake.fire():
            return
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        _close(self._sock)


__all__ = ["SockConn", "TooLong", "Wake"]
