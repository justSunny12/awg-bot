"""Сеть канала пары и гостевого канала в памяти: швы `Net`, `Listener`, `Conn` договора (`session/api.py`) без
сокетов.

Сторона сеанса (её получает тело): `Net.listen(addr, port) -> Listener`, `Net.connect(addr, port, timeout) -> Conn`
(второй стороны нет — `ConnectionRefusedError`), `Net.adopt(fd) -> Listener` (сокет от службы хоста);
`Listener.accept(timeout)` — соединение или `None` (срок вышел, слушатель закрыт, задача остановлена);
`Conn.send(line)` (соединение кончилось — `BrokenPipeError`), `Conn.recv(timeout)` — строка целиком с переводом
строки, `None` — вторая сторона закрыла; длиннее `envelope.MAX_LINE` — `ValueError`; за срок строки нет —
`TimeoutError` (как у сокета со сроком), `Conn.peer_addr()` — адрес второй стороны (у принятого — с какого адреса
набрал тест, у набранного — куда набрал сеанс), `Conn.close()`.

Сроки `accept` и `recv` считаются подставными монотонными часами стенда (`FakeClock.monotonic` — их же получает
сборка как `mono`): срок истекает по `clock.shift(…)`, а не по настоящему времени. Остановка задачи (`stop`)
снимает любое ожидание сразу.

Сторона теста (вторая сторона канала): `Net.accept_dial()` — следующее соединение, набранное сеансом (`Peer`);
`Net.dial(addr, port, src=…)` — подключиться к слушателю сеанса с адреса `src`; `Net.dial_fd(fd)` — к слушателю над сокетом службы хоста;
`Net.refuse(n)` — следующие `n` наборов отказать; `Net.dials` — наборы (адрес, порт, момент монотонных часов);
`Net.listening` — открытые слушатели. `Peer.send(line)`, `Peer.line()` — следующая строка сеанса (`b""` — сеанс
закрыл), `Peer.close()`, `Peer.closed`, `Peer.wait_closed()`, `Peer.idle()` — сеанс разобрал всё присланное.

Настоящее время — только потолок ожидания (`WAIT_S`): тест кончается на факте, а не на сроке.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Final

from awgbot.agent.wire import envelope
from tests5.kit import FakeClock

WAIT_S: Final = 10.0                    # потолок ожидания соединения и строки по настоящим часам
FACT_S: Final = 5.0                     # потолок ожидания факта, который приходит за миллисекунды
QUIET_S: Final = 0.3                    # «ничего не пришло»: сколько настоящего времени смотреть (только для отрицания)
STEP_S: Final = 0.005                   # шаг ожидания: подставные часы не будят условие


class Net:
    """Одно условие на всё: любое изменение будит всех ждущих."""

    def __init__(self, clock: FakeClock, stop: threading.Event) -> None:
        self._clock = clock
        self.stop = stop
        self.cv = threading.Condition()
        self.dials: list[tuple[str, int, float]] = []
        self.timeouts: list[float] = []
        self.listening: dict[tuple[str, int] | int, Listener] = {}
        self.listened: list[tuple[str, int] | int] = []
        self._queue: list[_Link] = []
        self._refuse = 0

    def now(self) -> float:
        return self._clock.monotonic()

    # ── шов сеанса ───────────────────────────────────────────────────────────
    def listen(self, addr: str, port: int) -> "Listener":
        with self.cv:
            where = (str(addr), int(port))
            lst = Listener(self, where)
            self.listening[where] = lst
            self.listened.append(where)
            self.cv.notify_all()
            return lst

    def adopt(self, fd: int) -> "Listener":
        with self.cv:
            lst = Listener(self, int(fd))
            self.listening[int(fd)] = lst
            self.listened.append(int(fd))
            self.cv.notify_all()
            return lst

    def connect(self, addr: str, port: int, timeout: float) -> "Conn":
        with self.cv:
            self.dials.append((str(addr), int(port), self.now()))
            self.timeouts.append(float(timeout))
            self.cv.notify_all()
            if self._refuse > 0:
                self._refuse -= 1
                raise ConnectionRefusedError(111, "refused")
            link = _Link(self, str(addr))
            self._queue.append(link)
            self.cv.notify_all()
            return link.conn

    # ── сторона теста ────────────────────────────────────────────────────────
    def refuse(self, n: int = 1) -> None:
        with self.cv:
            self._refuse = n

    def accept_dial(self, timeout: float = WAIT_S) -> "Peer":
        """Следующее соединение, которое набрал сеанс; не набрал за срок — `AssertionError`."""
        with self.cv:
            if not self.cv.wait_for(lambda: bool(self._queue), timeout):
                raise AssertionError(f"сеанс не подключился (наборов: {self.dials})")
            return self._queue.pop(0).peer

    def wait_dials(self, n: int, timeout: float = WAIT_S) -> bool:
        with self.cv:
            return self.cv.wait_for(lambda: len(self.dials) >= n, timeout)

    def wait_listen(self, where: tuple[str, int] | int, timeout: float = WAIT_S) -> "Listener":
        with self.cv:
            if not self.cv.wait_for(lambda: where in self.listening and not self.listening[where].closed, timeout):
                raise AssertionError(f"сеанс не слушает {where} (слушатели: {self.listened})")
            return self.listening[where]

    def dial(self, addr: str, port: int, timeout: float = WAIT_S, *, src: str | None = None) -> "Peer":
        """Подключиться к слушателю сеанса на (адрес, порт) с адреса `src` (`None` — адрес не узнать)."""
        return self._dial((str(addr), int(port)), timeout, src)

    def dial_fd(self, fd: int, timeout: float = WAIT_S, *, src: str | None = None) -> "Peer":
        return self._dial(int(fd), timeout, src)

    def _dial(self, where: tuple[str, int] | int, timeout: float, src: str | None) -> "Peer":
        lst = self.wait_listen(where, timeout)
        with self.cv:
            link = _Link(self, src)
            lst.backlog.append(link)
            self.cv.notify_all()
            return link.peer

    def tick(self) -> None:
        """Подставные часы сдвинулись: ждущие сроком проверят его заново."""
        with self.cv:
            self.cv.notify_all()


class Listener:
    def __init__(self, net: Net, where: tuple[str, int] | int) -> None:
        self.net = net
        self.where = where
        self.backlog: list[_Link] = []
        self.closed = False

    def accept(self, timeout: float) -> "Conn | None":
        net = self.net
        with net.cv:
            deadline = net.now() + float(timeout)
            while True:
                if self.backlog:
                    link = self.backlog.pop(0)
                    net.cv.notify_all()
                    return link.conn
                if self.closed or net.stop.is_set() or net.now() >= deadline:
                    return None
                net.cv.wait(STEP_S)

    def close(self) -> None:
        with self.net.cv:
            self.closed = True
            self.net.cv.notify_all()


class _Link:
    def __init__(self, net: Net, far: str | None) -> None:
        self.net = net
        self.far = far                                 # адрес второй стороны глазами сеанса
        self.up = bytearray()                          # сеанс → тест
        self.down = bytearray()                        # тест → сеанс
        self.sess_closed = False
        self.test_closed = False
        self.reading = False
        self.conn = Conn(self)
        self.peer = Peer(self)

    @property
    def ended(self) -> bool:
        return self.sess_closed or self.test_closed


class Conn:
    """Соединение глазами сеанса."""

    def __init__(self, link: _Link) -> None:
        self.link = link

    def send(self, line: bytes) -> None:
        link, net = self.link, self.link.net
        with net.cv:
            if link.ended:
                raise BrokenPipeError(32, "closed")
            link.up += bytes(line)
            net.cv.notify_all()

    def recv(self, timeout: float) -> bytes | None:
        link, net = self.link, self.link.net
        with net.cv:
            deadline = net.now() + float(timeout)
            while True:
                nl = link.down.find(b"\n")
                if nl >= 0:
                    line = bytes(link.down[:nl + 1])
                    del link.down[:nl + 1]
                    net.cv.notify_all()
                    if len(line) - 1 > envelope.MAX_LINE:
                        raise ValueError("line too long")
                    return line
                if link.ended:
                    return None
                if net.stop.is_set() or net.now() >= deadline:
                    raise TimeoutError("timed out")
                link.reading = True
                net.cv.notify_all()
                try:
                    net.cv.wait(STEP_S)
                finally:
                    link.reading = False

    def peer_addr(self) -> str | None:
        return self.link.far

    def close(self) -> None:
        link, net = self.link, self.link.net
        with net.cv:
            link.sess_closed = True
            net.cv.notify_all()


class Peer:
    """Соединение глазами второй стороны (теста)."""

    def __init__(self, link: _Link) -> None:
        self.link = link

    @property
    def closed(self) -> bool:
        with self.link.net.cv:
            return self.link.ended

    @property
    def closed_by_session(self) -> bool:
        with self.link.net.cv:
            return self.link.sess_closed

    def send(self, line: bytes) -> bool:
        link, net = self.link, self.link.net
        with net.cv:
            if link.ended:
                return False
            link.down += bytes(line)
            net.cv.notify_all()
            return True

    def line(self, timeout: float = WAIT_S) -> bytes:
        """Следующая строка сеанса; `b""` — сеанс закрыл соединение и строк больше нет; ни того, ни другого за срок —
        `AssertionError`."""
        link, net = self.link, self.link.net
        with net.cv:
            if not net.cv.wait_for(lambda: b"\n" in link.up or link.ended, timeout):
                raise AssertionError("сеанс не прислал строки и не закрыл соединение")
            nl = link.up.find(b"\n")
            if nl < 0:
                return b""
            line = bytes(link.up[:nl + 1])
            del link.up[:nl + 1]
            return line

    def has_line(self) -> bool:
        with self.link.net.cv:
            return b"\n" in self.link.up

    def wait_closed(self, timeout: float = WAIT_S) -> bool:
        link, net = self.link, self.link.net
        with net.cv:
            return net.cv.wait_for(lambda: link.ended, timeout)

    def idle(self) -> bool:
        with self.link.net.cv:
            return self.link.ended or (self.link.reading and b"\n" not in self.link.down)

    def wait_idle(self, timeout: float = WAIT_S) -> bool:
        net = self.link.net
        with net.cv:
            return net.cv.wait_for(lambda: self.link.ended or (self.link.reading and b"\n" not in self.link.down),
                                   timeout)

    def close(self) -> None:
        link, net = self.link, self.link.net
        with net.cv:
            link.test_closed = True
            net.cv.notify_all()


class MonoStop(threading.Event):
    """Событие остановки долгой задачи (`kernel.sched.Task.run(stop)`), у которого `wait(timeout)` считает срок
    подставными монотонными часами: пауза переподключения кончается сдвигом часов, а не настоящим временем."""

    def __init__(self, clock: FakeClock) -> None:
        super().__init__()
        self._clock = clock

    def wait(self, timeout: float | None = None) -> bool:
        if timeout is None:
            return super().wait()
        deadline = self._clock.monotonic() + float(timeout)
        while not self.is_set():
            if self._clock.monotonic() >= deadline:
                return False
            super().wait(STEP_S)
        return True


def wait(cond: Callable[[], Any], timeout: float = FACT_S) -> Any:
    """Значение `cond()`, как только оно истинно (сеанс разбирает слово в своём потоке); не дождались — последнее."""
    end = time.monotonic() + timeout
    value = cond()
    while not value and time.monotonic() < end:
        time.sleep(STEP_S)
        value = cond()
    return value


__all__ = ["Conn", "FACT_S", "Listener", "MonoStop", "Net", "Peer", "QUIET_S", "WAIT_S", "wait"]
