"""Транспорт канала шлюза в памяти: шлюз набирает адрес сервера, тест принимает соединение на месте сервера.

Зеркало `tests5/slots/_pipe.py` (там сервер слушает, а шлюз — тест; здесь наоборот). Сокетов нет, адреса — только
имена; срок чтения строки у шлюза считается подставными монотонными часами стенда (`FakeClock.monotonic`, те же часы
получает сборка канала), поэтому срок первой строки сервера истекает по `clock.shift(…)`, а не по настоящему времени.

Сторона шлюза (её получает тело, догадка шва — `_make.py`): `Net.connect(addr, port, timeout_s) -> Conn` (сервер
не принимает — `OSError`); `Conn.readline(limit, timeout_s) -> bytes | None` (строка с переводом строки; `b""` —
сервер закрыл; `None` — за срок строки нет), `Conn.write(data, timeout_s) -> bool` (`False` — соединения нет),
`Conn.close()`.

Сторона теста: `Net.accept()` — следующее соединение шлюза (`Peer`), `Net.dials` — все наборы адреса по порядку
(адрес, порт, момент монотонных часов), `Net.refuse(n)` — следующие `n` наборов отказать (`OSError`), `Net.tick()` —
часы сдвинулись (ждущие сроком проверяют его заново). `Peer.line()` — следующая строка шлюза (`b""` — шлюз закрыл),
`Peer.write(line)`, `Peer.close()`, `Peer.closed`, `Peer.idle()` — шлюз стоит в чтении и непрочитанной строки
сервера у него нет (разобрал всё присланное), счётчики `Peer.up` (байт от шлюза) и `Peer.down` (байт шлюзу),
`Peer.hold(after)` — шлюзу записать ещё `after` строк, следующая запись стоит, пока соединение не кончится (тогда
`False`, как у сокета, переставшего принимать) или тест не снимет предел (`Peer.release()`).

Настоящее время — только потолок ожидания (`WAIT_S`): тест кончается на факте, а не на сроке.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Final

from tests5.kit import FakeClock

WAIT_S: Final = 10.0                    # потолок ожидания соединения и строки по настоящим часам
FACT_S: Final = 5.0                     # потолок ожидания факта, который приходит за миллисекунды
STEP_S: Final = 0.5                     # шаг ожидания без срока: страховка от потерянного пробуждения


class Net:
    """Сторона набора адреса (шлюз) и приёма (тест). Одно условие на всё: любое изменение будит всех ждущих."""

    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self.cv = threading.Condition()
        self.dials: list[tuple[str, int, float]] = []
        self.links: list[_Link] = []
        self._queue: list[_Link] = []
        self._refuse = 0

    def now(self) -> float:
        return self._clock.monotonic()

    # ── шов шлюза ────────────────────────────────────────────────────────────
    def connect(self, addr: str, port: int, timeout_s: float) -> "Conn":
        with self.cv:
            self.dials.append((str(addr), int(port), self.now()))
            self.cv.notify_all()
            if self._refuse > 0:
                self._refuse -= 1
                raise ConnectionRefusedError(111, f"{addr}:{port} не принимает")
            link = _Link(self, str(addr), int(port))
            self.links.append(link)
            self._queue.append(link)
            self.cv.notify_all()
            return link.gw

    # ── сторона теста ────────────────────────────────────────────────────────
    def refuse(self, n: int = 1) -> None:
        with self.cv:
            self._refuse = n

    def accept(self, timeout: float = WAIT_S) -> "Peer":
        """Следующее соединение шлюза; не набрал за срок — `AssertionError`."""
        with self.cv:
            if not self.cv.wait_for(lambda: bool(self._queue), timeout):
                raise AssertionError(f"шлюз не подключился (наборов: {self.dials})")
            return self._queue.pop(0).peer

    def wait_dials(self, n: int, timeout: float = WAIT_S) -> bool:
        """Шлюз набрал адрес не меньше `n` раз (с начала теста)."""
        with self.cv:
            return self.cv.wait_for(lambda: len(self.dials) >= n, timeout)

    def count(self) -> int:
        with self.cv:
            return len(self.dials)

    def tick(self) -> None:
        with self.cv:
            for link in self.links:
                link.reading = False
            self.cv.notify_all()


class _Link:
    def __init__(self, net: Net, addr: str, port: int) -> None:
        self.net = net
        self.addr, self.port = addr, port
        self.up = bytearray()                          # шлюз → сервер
        self.down = bytearray()                        # сервер → шлюз
        self.gw_closed = False
        self.srv_closed = False
        self.reading = False                           # шлюз стоит в `readline` без целой строки
        self.allow: int | None = None                  # сколько ещё строк шлюзу записать (None — без предела)
        self.gw = Conn(self)
        self.peer = Peer(self)

    @property
    def ended(self) -> bool:
        return self.gw_closed or self.srv_closed


class Conn:
    """Соединение глазами шлюза (его берёт тело канала)."""

    def __init__(self, link: _Link) -> None:
        self.link = link

    def readline(self, limit: int, timeout_s: float | None) -> bytes | None:
        link, net = self.link, self.link.net
        with net.cv:
            deadline = None if timeout_s is None else net.now() + timeout_s
            while True:
                nl = link.down.find(b"\n")
                if nl >= 0:
                    line = bytes(link.down[:nl + 1])
                    del link.down[:nl + 1]
                    net.cv.notify_all()
                    return line
                if link.ended:
                    rest = bytes(link.down)
                    link.down.clear()
                    return rest
                if deadline is not None and net.now() >= deadline:
                    return None
                link.reading = True
                net.cv.notify_all()
                try:
                    net.cv.wait(STEP_S)
                finally:
                    link.reading = False

    def write(self, data: bytes, timeout_s: float) -> bool:
        link, net = self.link, self.link.net
        with net.cv:
            while link.allow == 0 and not link.ended:
                net.cv.wait(STEP_S)
            if link.ended:
                return False
            if link.allow is not None:
                link.allow -= 1
            link.up += data
            net.cv.notify_all()
            return True

    def close(self) -> None:
        link, net = self.link, self.link.net
        with net.cv:
            link.gw_closed = True
            net.cv.notify_all()


class Peer:
    """Соединение глазами подставного сервера (сторона теста)."""

    def __init__(self, link: _Link) -> None:
        self.link = link
        self.up = 0                                    # байт от шлюза
        self.down = 0                                  # байт шлюзу

    @property
    def addr(self) -> str:
        return self.link.addr

    @property
    def port(self) -> int:
        return self.link.port

    @property
    def closed(self) -> bool:
        with self.link.net.cv:
            return self.link.ended

    @property
    def gw_closed(self) -> bool:
        """Соединение закрыл шлюз (а не тест)."""
        with self.link.net.cv:
            return self.link.gw_closed

    def idle(self) -> bool:
        """Шлюз разобрал всё присланное: стоит в чтении, непрочитанной строки сервера нет (или соединения нет)."""
        with self.link.net.cv:
            return self.link.ended or (self.link.reading and b"\n" not in self.link.down)

    def write(self, line: bytes) -> bool:
        link, net = self.link, self.link.net
        with net.cv:
            if link.ended:
                return False
            link.down += line
            self.down += len(line)
            net.cv.notify_all()
            return True

    def line(self, timeout: float = WAIT_S) -> bytes:
        """Следующая строка шлюза; `b""` — соединение закрыто; ни того, ни другого за срок — `AssertionError`."""
        link, net = self.link, self.link.net
        with net.cv:
            if not net.cv.wait_for(lambda: b"\n" in link.up or link.ended, timeout):
                raise AssertionError("шлюз не прислал строки и не закрыл соединение")
            nl = link.up.find(b"\n")
            if nl < 0:
                return b""
            line = bytes(link.up[:nl + 1])
            del link.up[:nl + 1]
            self.up += len(line)
            return line

    def has_line(self) -> bool:
        with self.link.net.cv:
            return b"\n" in self.link.up

    def wait_closed(self, timeout: float = WAIT_S) -> bool:
        """Соединение закрыто (шлюзом или тестом) за срок; непрочитанные строки шлюза остаются в буфере."""
        link, net = self.link, self.link.net
        with net.cv:
            return net.cv.wait_for(lambda: link.ended, timeout)

    def wait_idle(self, timeout: float = WAIT_S) -> bool:
        """Шлюз дошёл до чтения и разобрал всё присланное — по живому соединению. Кончившееся соединение — `False`
        сразу: барьер открытия иначе принял бы обрыв за «открытие отработало» (в отличие от `idle()`)."""
        link, net = self.link, self.link.net
        with net.cv:
            net.cv.wait_for(lambda: link.ended or (link.reading and b"\n" not in link.down), timeout)
            return not link.ended and link.reading and b"\n" not in link.down

    def close(self) -> None:
        link, net = self.link, self.link.net
        with net.cv:
            link.srv_closed = True
            net.cv.notify_all()

    def hold(self, after: int) -> None:
        link, net = self.link, self.link.net
        with net.cv:
            link.allow = after
            net.cv.notify_all()

    def release(self) -> None:
        link, net = self.link, self.link.net
        with net.cv:
            link.allow = None
            net.cv.notify_all()


# ── долгая задача в потоке теста ─────────────────────────────────────────────

class Runner:
    """Долгая задача `gw.channel.session`, запущенная тестом в своём потоке (как её запускает ядро)."""

    def __init__(self, task: Any) -> None:
        self.task = task
        self.stop = threading.Event()
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._body, name=getattr(task, "name", "task"), daemon=True)
        self.thread.start()

    def _body(self) -> None:
        try:
            self.task.run(self.stop)
        except BaseException as e:            # noqa: BLE001 — сбой задачи — провал теста на остановке
            self.error = e

    def halt(self, timeout: float | None = None) -> bool:
        from awgbot.agent.kernel.sched import TASK_STOP_S
        self.stop.set()
        self.thread.join(TASK_STOP_S if timeout is None else timeout)
        return not self.thread.is_alive()


def wait(cond: Callable[[], Any], timeout: float = FACT_S) -> Any:
    """Значение `cond()`, как только оно истинно (шлюз разбирает слово в своём потоке); не дождались — последнее."""
    end = time.monotonic() + timeout
    value = cond()
    while not value and time.monotonic() < end:
        time.sleep(0.005)
        value = cond()
    return value


__all__ = ["Conn", "FACT_S", "Net", "Peer", "Runner", "STEP_S", "WAIT_S", "wait"]
