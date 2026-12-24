"""Транспорт канала в памяти — общий способ стенда области подать соединение слушателю слотов.

Слушатель канала (долгая задача `slots.channel`) берёт соединения через шов `channel.transport.Transport` — аргумент
`transport` сборки слотов. Стенд ставит туда `Pipe`: слушатели и соединения в памяти, без сокетов (одинаково на
macOS и Linux, без адресов `127.0.0.5+`). Настоящий TCP на петле остаётся только тестам самого слушателя и адресов
(`channel/_make.py`).

Что из договора: `Transport.listen(addr, port)` (адрес не поднят — `OSError`), `Listener.accept(timeout_s)`,
`Conn` слушателя — `local`, `peer`, `readline(limit, timeout_s)` (`b""` — конец, `None` — за срок строки нет,
длиннее `limit` — `TooLong`), `write`, `close` (`channel/transport.py`).

Догадки стенда (одно место):
- срок `readline` транспорт в памяти считает подставными монотонными часами стенда (`FakeClock.monotonic`, те же
  часы получает сборка): срок первого слова соединения истекает по `w.clock.shift(…)`, а не по настоящему времени;
  сдвиг часов будит ждущих (`Pipe.tick`);
- «сервер разобрал всё присланное» — событие, а не пауза: читатель сервера стоит в `readline` и в его буфере нет
  целой строки (`End.read`, `End.recv`, `End.line`); всё, что сервер ответил на присланное, к этому моменту уже
  записано (ответы на слово уходят раньше, чем разбирается следующее);
- настоящее время — только потолок ожидания (`WAIT_S`): тест кончается на факте, а не на сроке.

Соединение глазами шлюза — `End`: `send(line)`, `recv(timeout_s) -> bytes | None` (строка; `None` — сервер закрыл
или разобрал всё и молчит), `read() -> list[bytes]` (что сервер написал, когда разобрал всё присланное), `line()`
(строка; `b""` — закрыл; молчит — `AssertionError`), `closed`, `close()`, счётчики `sent`, `received`. Обёртка со
словами провода — `GwConn` (подставной шлюз `Gw` разбирает и проверяет каждую строку сервера).
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable, Final, Protocol

from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.sockconn import TooLong
from tests5.kit import FakeClock

from ._gw import Gw

WAIT_S: Final = 10.0                    # потолок ожидания соединения и ответа по настоящим часам
FACT_S: Final = 3.0                     # потолок ожидания факта в базе (`wait`): факт приходит за миллисекунды
STEP_S: Final = 2.0                     # шаг ожидания без срока: страховка от потерянного пробуждения


class Pipe:
    """`channel.transport.Transport` в памяти. Одно условие на всё: любое изменение будит всех ждущих."""

    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self.cv = threading.Condition()
        self._listeners: dict[tuple[str, int], _Listener] = {}
        self._down: set[str] = set()
        self.links: list[_Link] = []

    def now(self) -> float:
        return self._clock.monotonic()

    # ── шов слушателя ────────────────────────────────────────────────────────
    def listen(self, addr: str, port: int) -> "_Listener":
        with self.cv:
            if addr in self._down:
                raise OSError(99, f"адрес {addr} на хосте не поднят")
            key = (str(addr), int(port))
            if key in self._listeners:
                raise OSError(98, f"{addr}:{port} уже слушают")
            lis = _Listener(self, key)
            self._listeners[key] = lis
            self.cv.notify_all()
            return lis

    # ── сторона теста ────────────────────────────────────────────────────────
    def listening(self, addr: str, port: int) -> bool:
        with self.cv:
            return (str(addr), int(port)) in self._listeners

    def wait_listening(self, addr: str, port: int, *, up: bool = True, timeout: float = WAIT_S) -> bool:
        """Дождаться, что на `addr:port` слушатель есть (`up=False` — что его нет)."""
        key = (str(addr), int(port))
        with self.cv:
            return self.cv.wait_for(lambda: (key in self._listeners) == up, timeout)

    def dial(self, local: str, port: int, peer: str, *, timeout: float = WAIT_S) -> "End":
        """Шлюз с адреса `peer` открывает соединение на `local:port`; слушателя нет за срок — `AssertionError`."""
        key = (str(local), int(port))
        with self.cv:
            if not self.cv.wait_for(lambda: key in self._listeners, timeout):
                raise AssertionError(f"на {local}:{port} слушателя канала нет "
                                     f"(слушают: {sorted(self._listeners)})")
            link = _Link(self, local=str(local), peer=str(peer))
            self.links.append(link)
            self._listeners[key].queue.append(link.server)
            self.cv.notify_all()
            return link.gateway

    def down(self, *addrs: str) -> None:
        """Адреса на хосте не подняты: слушатель на них не встанет (`listen` — `OSError`)."""
        with self.cv:
            self._down |= set(addrs)

    def up(self, *addrs: str) -> None:
        with self.cv:
            self._down -= set(addrs)

    def tick(self) -> None:
        """Подставные часы сдвинулись: ждущие сроком своих часов проверяют его заново (до их проверки сервер не
        считается разобравшим присланное — истёкший срок может закрыть соединение)."""
        with self.cv:
            for link in self.links:
                link.reading = False
            self.cv.notify_all()

    def _gone(self, key: tuple[str, int], lis: "_Listener") -> None:
        if self._listeners.get(key) is lis:
            del self._listeners[key]


class _Listener:
    def __init__(self, pipe: Pipe, key: tuple[str, int]) -> None:
        self._pipe = pipe
        self.key = key
        self.queue: list[ServerEnd] = []
        self.closed = False

    def accept(self, timeout_s: float) -> "ServerEnd | None":
        cv = self._pipe.cv
        with cv:
            cv.wait_for(lambda: self.queue or self.closed, timeout_s)
            if self.closed or not self.queue:
                return None
            return self.queue.pop(0)

    def close(self) -> None:
        cv = self._pipe.cv
        with cv:
            if self.closed:
                return
            self.closed = True
            self._pipe._gone(self.key, self)
            for end in self.queue:                     # не принятые соединения — отбой, как у закрытого сокета
                end.link.srv_closed = True
            self.queue.clear()
            cv.notify_all()


class _Link:
    """Одно соединение: два буфера и признаки закрытия сторон, под условием транспорта."""

    def __init__(self, pipe: Pipe, *, local: str, peer: str) -> None:
        self.pipe = pipe
        self.up = bytearray()                          # шлюз → сервер
        self.down = bytearray()                        # сервер → шлюз
        self.srv_closed = False
        self.gw_closed = False
        self.reading = False                           # читатель сервера стоит в `readline` без целой строки
        self.server = ServerEnd(self, local, peer)
        self.gateway = End(self)

    @property
    def ended(self) -> bool:
        return self.srv_closed or self.gw_closed

    def idle(self) -> bool:
        """Сервер разобрал всё присланное: стоит в чтении, целой строки в буфере нет (или соединения нет)."""
        return self.ended or (self.reading and b"\n" not in self.up)


class ServerEnd:
    """`channel.transport.Conn` — сторона слушателя."""

    def __init__(self, link: _Link, local: str, peer: str) -> None:
        self.link = link
        self.local = local
        self.peer = peer

    def readline(self, limit: int, timeout_s: float | None) -> bytes | None:
        link, pipe = self.link, self.link.pipe
        with pipe.cv:
            deadline = None if timeout_s is None else pipe.now() + timeout_s
            while True:
                nl = link.up.find(b"\n")
                if nl >= 0:
                    line = bytes(link.up[:nl + 1])
                    del link.up[:nl + 1]
                    pipe.cv.notify_all()
                    if len(line) > limit:
                        raise TooLong()
                    return line
                if len(link.up) > limit:
                    raise TooLong()
                if link.ended:
                    return b""
                if deadline is not None and pipe.now() >= deadline:
                    return None
                link.reading = True
                pipe.cv.notify_all()
                try:
                    pipe.cv.wait(STEP_S)
                finally:
                    link.reading = False

    def write(self, data: bytes, timeout_s: float) -> bool:
        link, pipe = self.link, self.link.pipe
        with pipe.cv:
            if link.ended:
                return False
            link.down += data
            pipe.cv.notify_all()
            return True

    def close(self) -> None:
        link, pipe = self.link, self.link.pipe
        with pipe.cv:
            link.srv_closed = True
            pipe.cv.notify_all()


class End:
    """Соединение глазами шлюза (сторона теста)."""

    def __init__(self, link: _Link) -> None:
        self.link = link
        self.sent = 0                                  # байт серверу
        self.received = 0                              # байт от сервера

    @property
    def closed(self) -> bool:
        """Сервер закрыл соединение (или шлюз сам)."""
        with self.link.pipe.cv:
            return self.link.ended

    def idle(self) -> bool:
        """Сервер принял соединение и разобрал всё присланное: стоит в чтении (или соединения уже нет)."""
        with self.link.pipe.cv:
            return self.link.idle()

    def send(self, line: bytes) -> bool:
        """`False` — соединения уже нет."""
        link, pipe = self.link, self.link.pipe
        with pipe.cv:
            if link.ended:
                return False
            link.up += line
            self.sent += len(line)
            pipe.cv.notify_all()
            return True

    def _take(self) -> bytes | None:
        nl = self.link.down.find(b"\n")
        if nl < 0:
            return None
        line = bytes(self.link.down[:nl + 1])
        del self.link.down[:nl + 1]
        self.received += len(line)
        return line

    def _next(self, timeout: float, *, strict: bool = True) -> bytes | None:
        """Строка сервера; `b""` — закрыл (остаток без перевода строки — им); `None` — разобрал всё и молчит;
        не разобрал за срок — `AssertionError` (`strict=False` — `None`)."""
        link, pipe = self.link, self.link.pipe
        with pipe.cv:
            ready = pipe.cv.wait_for(lambda: b"\n" in link.down or link.ended or link.idle(), timeout)
            line = self._take()
            if line is not None:
                return line
            if link.ended:
                rest = bytes(link.down)
                link.down.clear()
                self.received += len(rest)
                return rest
            if not ready and strict:
                raise AssertionError("сервер не разобрал присланное за срок ожидания")
            return None

    def line(self, timeout: float = WAIT_S) -> bytes:
        """Следующая строка сервера; `b""` — сервер закрыл; разобрал всё и молчит — `AssertionError`."""
        got = self._next(timeout)
        if got is None:
            raise AssertionError("сервер не ответил и не закрыл соединение")
        return got

    def recv(self, timeout_s: float = WAIT_S) -> bytes | None:
        """Строка сервера; `None` — сервер закрыл соединение или разобрал всё и молчит."""
        got = self._next(timeout_s, strict=False)
        return got or None

    def read(self) -> list[bytes]:
        """Строки, которые сервер написал к моменту, когда разобрал всё присланное (или закрыл соединение)."""
        link, pipe = self.link, self.link.pipe
        with pipe.cv:
            if not pipe.cv.wait_for(link.idle, WAIT_S):
                raise AssertionError("сервер не разобрал присланное за срок ожидания")
            out: list[bytes] = []
            while (line := self._take()) is not None:
                out.append(line)
            return out

    def close(self) -> None:
        link, pipe = self.link, self.link.pipe
        with pipe.cv:
            link.gw_closed = True
            pipe.cv.notify_all()


# ── соединение со словами провода ────────────────────────────────────────────

class Wire(Protocol):
    sent: int
    received: int

    def send(self, line: bytes) -> bool: ...

    def line(self, timeout: float = WAIT_S) -> bytes: ...

    def close(self) -> None: ...


class GwConn:
    """Соединение подставного шлюза со словами провода: строки GL1 собирает и проверяет `Gw` (подпись своим нонсом,
    растущий `seq`, первое слово сервера формы 5.x), байты — `end` (в памяти либо TCP)."""

    def __init__(self, gw: Gw, end: Wire) -> None:
        self.gw = gw
        self.end = end
        self.got: list[kinds.Message] = []        # все слова сервера, разобранные `Gw.take`, по порядку

    @property
    def sent(self) -> int:
        return self.end.sent

    @property
    def received(self) -> int:
        return self.end.received

    def send(self, line: bytes) -> bool:
        """`False` — сервер уже закрыл соединение."""
        return self.end.send(line)

    def line(self, timeout: float = WAIT_S) -> bytes:
        return self.end.line(timeout)

    def take(self, kind: str | None = None, timeout: float = WAIT_S) -> kinds.Message:
        """Следующее слово сервера (`kind` — первое слово этого вида; прочие — в `got`). Сервер закрыл — ошибка."""
        while True:
            raw = self.end.line(timeout)
            if not raw:
                raise AssertionError(f"сервер закрыл соединение, не прислав {kind or 'слова'}; было: "
                                     f"{[m.kind for m in self.got]}")
            msg = self.gw.take(raw)
            self.got.append(msg)
            if kind is None or msg.kind == kind:
                return msg

    def hello(self, line: bytes | None = None) -> None:
        self.send(self.gw.hello() if line is None else line)

    def open(self, **fields: Any) -> kinds.Message:
        """Обычная сессия: `hello` своей линии и первое слово сервера (`role`)."""
        self.send(self.gw.hello(**fields))
        return self.take()

    def rest(self, timeout: float = WAIT_S) -> bytes:
        """Всё, что сервер прислал до закрытия соединения (не закрыл — `AssertionError`)."""
        out = b""
        while True:
            raw = self.end.line(timeout)
            if not raw:
                return out
            out += raw

    def closed(self, timeout: float = WAIT_S) -> bool:
        """Сервер закрыл соединение (слова до закрытия разобраны в `got`)."""
        for raw in self.rest(timeout).splitlines(keepends=True):
            self.got.append(self.gw.take(raw))
        return True

    def close(self) -> None:
        self.end.close()


# ── долгая задача слушателя в потоке теста ───────────────────────────────────

class Runner:
    """Долгая задача `slots.channel`, запущенная тестом в своём потоке (как её запускает ядро)."""

    def __init__(self, task: Any, owner: Any = None) -> None:
        self.task = task
        self.owner = owner
        self.test = _current_test()
        self.stop = threading.Event()
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._body, name=task.name, daemon=True)
        self.thread.start()

    def _body(self) -> None:
        try:
            self.task.run(self.stop)
        except BaseException as e:            # noqa: BLE001 — сбой задачи — провал теста на остановке
            self.error = e

    def halt(self, timeout: float | None = None) -> bool:
        """Остановка процесса, как у ядра: `stop`, побудка задачи (`Task.wake`) и ожидание не дольше `timeout` (по
        умолчанию — срок остановки ядра)."""
        from awgbot.agent.kernel.sched import TASK_STOP_S
        self.stop.set()
        wake = getattr(self.task, "wake", None)
        if wake is not None:
            wake()
        self.thread.join(TASK_STOP_S if timeout is None else timeout)
        return not self.thread.is_alive()


_RUNNING: list[Runner] = []                    # слушатели, запущенные стендами (их останавливает следующий тест)


def _current_test() -> str:
    return os.environ.get("PYTEST_CURRENT_TEST", "").rsplit(" ", 1)[0]


def start(task: Any, owner: Any, same: Callable[[Any], bool]) -> Runner:
    """Запустить слушатель стенда `owner`; прежде — остановить слушатели прошлых тестов и прежних «процессов» той
    же базы (`same(owner_прежнего)`): конфтесты порций стенды не закрывают, а поток слушателя держал бы стенд."""
    test = _current_test()
    for old in list(_RUNNING):
        if old.test != test or (old.owner is not owner and same(old.owner)):
            old.halt(1.0)
            _RUNNING.remove(old)
    run = Runner(task, owner)
    _RUNNING.append(run)
    return run


def wait(cond: Callable[[], Any], timeout: float = FACT_S) -> Any:
    """Значение `cond()`, как только оно истинно (сервер разбирает слово в своём потоке); не дождались — последнее."""
    end = time.monotonic() + timeout
    value = cond()
    while not value and time.monotonic() < end:
        time.sleep(0.005)
        value = cond()
    return value


__all__ = ["End", "FACT_S", "GwConn", "Pipe", "Runner", "ServerEnd", "STEP_S", "WAIT_S", "Wire", "start", "wait"]
