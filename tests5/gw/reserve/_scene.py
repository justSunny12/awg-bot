"""Служба хоста и сеть модуля `gw.reserve` глазами стенда: линк к резерву и зонды (`HostScene` над `FakeHost`),
шов `net` сборки (`Net`: сокеты зондов, ожидание по событию, соединение гостевого канала, проба аплинка, имена) и шов
`dns` (`Auth`: запись у авторитетного сервера)."""
from __future__ import annotations

import socket
import threading
from typing import Any

from awgbot.agent.gw.reserve._net import SockStream
from awgbot.core.link.model import RsvState, Transfer
from awgbot.core.model import Ran
from awgbot.core.net import api as net_api
from awgbot.core.zone.model import QuoIface, QuoState
from tests5.kit import FakeHost

from ._peer import WAIT_S, Dgram


def ran(how: str | None = None, *, why: str | None = None, text: str = "") -> Ran[Any]:
    if why is not None:
        return Ran(end="refused", why=why, text=text)          # type: ignore[arg-type]
    return Ran(end="ok", how=how, text=text)                  # type: ignore[arg-type]


# ── служба хоста ──────────────────────────────────────────────────────────────
class HostScene:
    """Линк к резерву и зонды глазами службы хоста: состояние меняют вызовы модуля; счётчик приёма линка растёт
    на каждом чтении, пока `alive`."""

    def __init__(self, net: "Net") -> None:
        self.host = FakeHost()
        self.net = net
        self.conf = self.up = self.open = self.tg = False
        self.sources: tuple[str, ...] = ()
        self.present = True
        self.alive = True
        self.rx = 1000
        self.tx = 500
        self.quo: dict[str, QuoIface] = {}
        self.fds = 100
        h = self.host
        h.answer_with("link.gw_rsv_state", lambda: RsvState(conf=self.conf, up=self.up, open=self.open,
                                                             sources=self.sources, tg=self.tg))   # type: ignore[arg-type]
        h.answer_with("link.gw_rsv_transfer", self._transfer)
        h.answer_with("link.gw_rsv_up", self._up)
        h.answer_with("link.gw_rsv_put", self._put)
        h.answer_with("link.gw_rsv_reassert", lambda: ran("done"))
        h.answer_with("link.gw_rsv_tg", self._tg)
        h.answer_with("zone.quo_state", lambda env: QuoState(ns=bool(self.quo), ifaces=tuple(self.quo.values())))
        h.answer_with("zone.quo_up", self._quo_up)
        h.answer_with("zone.quo_down", self._quo_down)
        h.answer_with("zone.quo_wipe", self._quo_wipe)
        h.answer_with("net.socket", self._socket)

    def _transfer(self) -> Transfer:
        if self.present and self.alive:
            self.rx += 4096
            self.tx += 512
        return Transfer(present=self.present, rx=self.rx, tx=self.tx)    # type: ignore[arg-type]

    def _up(self, conf: Any, admin_ips: Any) -> Ran[Any]:
        self.conf = self.up = True
        return ran("up")

    def _put(self, step: str, sources: tuple[str, ...] = ()) -> Ran[Any]:
        if step == "open":
            self.open, self.sources = True, tuple(sources)
            return ran("opened")
        self.open, self.sources = False, ()
        if step == "down":
            self.up = False
            return ran("down")
        if step == "remove":
            self.conf = self.up = False
            return ran("removed")
        return ran("closed")

    def _tg(self, on: bool) -> Ran[Any]:
        self.tg = on
        return ran("on" if on else "off")

    def _quo_up(self, env: Any, name: str, probe: Any, port: Any) -> Ran[Any]:
        self.quo[name] = QuoIface(name=name, conf=True, up=True, handshake_age=5)   # type: ignore[arg-type]
        return ran("up")

    def _quo_down(self, env: Any, name: str) -> Ran[Any]:
        self.quo.pop(name, None)
        return ran("done")

    def _quo_wipe(self, env: Any) -> Ran[Any]:
        self.quo.clear()
        return ran("done")

    def _socket(self, purpose: str, addr: str | None = None, port: int | None = None, iface: str | None = None) -> int:
        assert purpose == "quo_probe", f"сокет назначения {purpose!r} у стороны шлюза резерва не ожидался"
        self.fds += 1
        self.net.add_dgram(self.fds, str(addr))
        return self.fds

    def ops(self, prefix: str = "") -> list[str]:
        return [op for op in self.host.ops() if op.startswith(prefix)]


# ── сеть модуля (швы сборки) ──────────────────────────────────────────────────
class Net:
    """Шов `net` сборки: сокеты зондов (дескриптор — у службы хоста), ожидание ответов по событию, соединение
    гостевого канала, проба аплинка, разрешение имени."""

    def __init__(self) -> None:
        self.host: FakeHost | None = None
        self.cv = threading.Condition()           # общий для ответчиков зондов: ожидание задачи — по событию
        self.down = False                         # задачи останавливаются: ожидание отпускается сразу
        self.gen = 0                              # растёт с каждым новым сокетом зонда
        self.dials: list[tuple[str, int]] = []
        self.ends: list[socket.socket] = []
        self.dgrams: dict[int, Dgram] = {}
        self.uplink_answers: list[bool] = []
        self.uplink_asked: list[tuple[str, str]] = []
        self.resolved: list[str] = []
        self.refuse_dial = False
        self.waits: list[float] = []              # сроки, которые модуль передал ожиданию ответов, по порядку
        self.instant = False                      # оборот задачи зондов в потоке теста: ожидание не ждёт

    # ── сокеты зондов ────────────────────────────────────────────────────────
    def add_dgram(self, fd: int, addr: str) -> Dgram:
        with self.cv:
            d = Dgram(fd, addr, self.cv)
            self.dgrams[fd] = d
            self.gen += 1
            self.cv.notify_all()
            return d

    def probe(self, addr: str) -> Dgram:
        assert self.host is not None
        fd = self.host.of("net", net_api.Api).socket("quo_probe", addr=addr)
        return self.dgrams[int(fd)]

    def wait(self, socks: Any, timeout_s: float) -> list[Dgram]:
        """Готовые к чтению: ждёт ответа теста, нового сокета или остановки задач (срок модуля не считается —
        `WAIT_S` только предохранитель)."""
        mine = [d for d in socks if isinstance(d, Dgram)]
        with self.cv:
            self.waits.append(float(timeout_s))
            if self.instant:
                return [d for d in mine if d.ready()]
            gen = self.gen
            for d in mine:
                d.reads += 1                      # читатель снова ждёт: прежний ответ разобран
            self.cv.notify_all()
            self.cv.wait_for(lambda: self.down or self.gen != gen or any(d.ready() for d in mine), timeout=WAIT_S)
            return [d for d in mine if d.ready()]

    def shutdown(self) -> None:
        with self.cv:
            self.down = True
            self.cv.notify_all()

    def by_addr(self, addr: str) -> list[Dgram]:
        return [d for d in self.dgrams.values() if d.addr == addr]

    # ── гостевой канал ───────────────────────────────────────────────────────
    def dial(self, host: str, port: int, timeout_s: float) -> SockStream:
        with self.cv:
            if self.down:
                raise ConnectionRefusedError("задачи остановлены")
            self.dials.append((str(host), int(port)))
            if self.refuse_dial:
                self.cv.notify_all()
                raise ConnectionRefusedError("резерв не принимает")
            mine, theirs = socket.socketpair()
            self.ends.append(theirs)
            self.cv.notify_all()
            return SockStream(mine)

    def wait_dial(self, count: int) -> socket.socket | None:
        """Второй конец `count`-го звонка; звонок отказан (`refuse_dial`) — `None`."""
        with self.cv:
            ok = self.cv.wait_for(lambda: len(self.dials) >= count, timeout=WAIT_S)
            assert ok, "клиент гостевого канала не позвонил резерву"
            refused = len(self.ends) < count
        return None if refused else self.ends[count - 1]

    # ── аплинк и имена ───────────────────────────────────────────────────────
    def uplink_dns(self, iface: str, resolver: str, timeout_s: float) -> bool:
        self.uplink_asked.append((str(iface), str(resolver)))
        return self.uplink_answers.pop(0) if self.uplink_answers else False

    def resolve4(self, host: str, timeout_s: float) -> str:
        self.resolved.append(host)
        return host if _is_ip(host) else ""


def _is_ip(host: str) -> bool:
    try:
        socket.inet_aton(host)
    except OSError:
        return False
    return host.count(".") == 3


class Auth:
    """Шов `dns`: запись у авторитетного сервера; `answer = None` — не прочиталась (`OSError`)."""

    def __init__(self, answer: tuple[str, ...] | None) -> None:
        self.answer: tuple[str, ...] | None = answer
        self.asked: list[str] = []

    def addrs(self, name: str) -> tuple[str, ...]:
        self.asked.append(name)
        if self.answer is None:
            raise OSError("silent")
        return self.answer


__all__ = ["Auth", "HostScene", "Net", "ran"]
