"""_make.py — стенд сокетов кворума стороны сервера: ответчик и оборот долгой задачи над подставными соседями.

Сторона лидера, сторона хоста, `peers`, шов датаграмм и половина своих голосующих — подставные по договорам; за ними
мир стенда: раздел `quo` своего `st` (`pair` / `unpair`), основной интерфейс и его индекс (`iface`, `index`), очередь
ждущих датаграмм (`push`, `probe`), сроки соседей (`lead_wait`, `voters_wait`). Каждый вызов соседа пишется в `log`
до исхода — сорвавшийся тоже; `breaks("lead.due")` — вызов с этого места бросает, `mends` — снова отвечает.

Сквозным тестам стенд принимает настоящую сторону лидера (`lead=`), её часы (`clock=`) и настоящий шов (`dgram=`).
Событие остановки `Stop` не спит: `wait` пишет срок, `is_set` становится истинным после заданного числа оборотов.
"""
from __future__ import annotations

import itertools
import threading
from dataclasses import dataclass, field, fields
from typing import Any, Callable, Iterator

from awgbot.agent.kernel.host.errors import HostRefusal, HostRefused
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers import model as peers_model
from awgbot.agent.reserve.quorum.api import Dgram, QuorumHost
from awgbot.agent.reserve.quorum.responder import Responder
from awgbot.agent.reserve.quorum.sock_model import LeadDoor, VoterTurn
from awgbot.agent.reserve.quorum.sockets import Sockets
from awgbot.agent.wire.pair import st as st_wire
from awgbot.agent.wire.quorum import addrs as qaddrs
from awgbot.agent.wire.quorum import probe as probe_wire
from tests5.kit import FakeClock, fake

LOGGER = "awgbot.agent.reserve"
IFACE = "awg0"
PORT = 8790
SRC_PORT = 40123                         # порт источника проб стенда
INDEX = 7                                # индекс основного интерфейса в ядре системы

_pm: Any = peers_model
_sw: Any = st_wire
_qa: Any = qaddrs
_pw: Any = probe_wire


def host_refused(why: str = "") -> HostRefused:
    refusal: Any = HostRefusal
    return HostRefused(refusal(op="net.socket", code="unavailable", why=why))


def quo(l: str = "a", active: bool = True, port: int = PORT) -> Any:
    tm = _sw.TimingDigits(**{f.name: 30 for f in fields(_sw.TimingDigits)})
    return _sw.StQuo(l=l, g=1, members=("a", "b"), active=active, why=(), port=port, tm=tm)


def reply_to(p: Any) -> Any:
    """Ответ машины лидера на пробу — настоящий `Reply` с её номером."""
    return _pw.Reply(p.l, p.g, p.e, "lead", p.s, 2, 3)


class Stop(threading.Event):
    """Событие остановки долгой задачи, которое не спит: `wait` пишет срок; с числом оборотов `is_set` становится
    истинным после стольких проверок, без числа — как у настоящего события."""

    def __init__(self, turns: int | None = None) -> None:
        super().__init__()
        self.left = turns
        self.waits: list[float | None] = []

    def is_set(self) -> bool:
        if self.left is None:
            return super().is_set()
        if self.left <= 0:
            return True
        self.left -= 1
        return False

    def wait(self, timeout: float | None = None) -> bool:
        self.waits.append(timeout)
        return False


@dataclass
class Rig:
    clock: Any
    lead: Any
    host: Any
    peers: Any
    dgram: Any
    voters: Any
    responder: Any = None
    sockets: Any = None
    stop: Stop = field(default_factory=Stop)
    st: Any = None
    iface: str | None = IFACE
    index: dict[str, int] = field(default_factory=lambda: {IFACE: INDEX})
    lead_wait: float | None = None
    voters_wait: float | None = None
    reply: Callable[[Any], Any] = reply_to
    send_out: bool = True
    fd_of: Callable[[], int] | None = None           # дескриптор ответом `host.socket`; не назван — номера по счёту
    on_recv: Callable[[float], None] | None = None   # что делает мир, пока шов ждёт датаграмму
    on_socket: Callable[[], None] | None = None      # что делает мир, пока служба хоста открывает сокет
    queue: list[tuple[bytes, tuple[str, int]]] = field(default_factory=list)
    fds: list[int] = field(default_factory=list)
    fail: dict[str, BaseException] = field(default_factory=dict)
    log: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    turned: threading.Event = field(default_factory=threading.Event)
    nets: int = 0
    start: int = 0
    _numbers: Iterator[int] = field(default_factory=lambda: itertools.count(100))

    # ── мир за подставными соседями ──────────────────────────────────────────
    def _note(self, what: str, **args: Any) -> None:
        self.log.append((what, args))
        error = self.fail.get(what)
        if error is not None:
            raise error

    def _st_part(self) -> Any:
        self._note("lead.st_part")
        return self.st

    def _wait_s(self) -> float | None:
        self._note("lead.wait_s")
        return self.lead_wait

    def _due(self) -> None:
        self.turned.set()
        self._note("lead.due")

    def _probe_in(self, p: Any) -> Any:
        self._note("lead.probe_in", p=p)
        return self.reply(p)

    def _socket(self, purpose: str, addr: str, port: int | None = None, iface: str | None = None) -> int:
        self.log.append(("host.socket", dict(purpose=purpose, addr=addr, port=port, iface=iface)))
        if self.on_socket is not None:
            self.on_socket()
        error = self.fail.get("host.socket")
        if error is not None:
            raise error
        fd = self.fd_of() if self.fd_of is not None else next(self._numbers)
        self.fds.append(fd)
        return fd

    def _ifaces(self) -> list[Any]:
        self._note("peers.ifaces")
        if self.iface is None:
            return []
        return [_pm.Iface(name=self.iface, role="main", subnet="10.8.1.0/24", port=443, declared=None)]

    def _net(self) -> Any:
        self.nets += 1
        return self.dgram

    def _adopt(self, fd: int) -> None:
        self._note("dgram.adopt", fd=fd)

    def _send(self, data: bytes, to: tuple[str, int]) -> bool:
        self._note("dgram.send", data=data, to=to)
        return self.send_out

    def _recv(self, timeout: float) -> tuple[bytes, tuple[str, int]] | None:
        self._note("dgram.recv", timeout=timeout)
        if self.on_recv is not None:
            self.on_recv(timeout)
        return self.queue.pop(0) if self.queue else None

    def _close(self) -> None:
        self._note("dgram.close")

    def _v_wait(self) -> float | None:
        self._note("voters.wait_s")
        return self.voters_wait

    def _v_turn(self) -> None:
        self._note("voters.turn")

    def _v_close(self) -> None:
        self._note("voters.close")

    def _ifindex(self, name: str) -> int:
        self._note("ifindex", name=name)
        return self.index.get(str(name), 0)

    # ── мир вокруг ───────────────────────────────────────────────────────────
    def pair(self, l: str = "a", *, active: bool = True, port: int = PORT) -> None:
        self.st = quo(l, active, port)

    def unpair(self) -> None:
        self.st = None

    def push(self, data: bytes, ip: str, port: int = SRC_PORT) -> None:
        self.queue.append((data, (ip, port)))

    def probe(self, node: str, s: int = 1, *, l: str = "a", ip: str | None = None) -> Any:
        """Проба узла ждёт на сокете; адрес источника не назван — адрес зонда этого узла."""
        p = _pw.Probe(l, 1, node, 0, "see", s)
        self.push(p.encode(), ip or _qa.node_addr(l, node))
        return p

    def breaks(self, what: str, error: BaseException | None = None) -> None:
        self.fail[what] = error or RuntimeError("DUMMY")

    def mends(self, what: str) -> None:
        self.fail.pop(what, None)

    def shift(self, seconds: float) -> None:
        self.clock.shift(seconds=seconds)

    def turn(self, timeout: float = 1.0) -> None:
        self.responder.turn(timeout)

    def spin(self) -> None:
        self.sockets.turn(self.stop)

    # ── чтения стенда ────────────────────────────────────────────────────────
    def mark(self) -> None:
        """С этого места считать вызовы соседей заново."""
        self.start = len(self.log)

    def names(self, *only: str) -> list[str]:
        return [what for what, _ in self.log[self.start:] if not only or what in only]

    def count(self, what: str) -> int:
        return len(self.names(what))

    def args(self, what: str) -> list[dict[str, Any]]:
        return [args for w, args in self.log[self.start:] if w == what]

    def waits(self) -> list[float]:
        return [a["timeout"] for a in self.args("dgram.recv")]

    def sent(self) -> list[tuple[bytes, tuple[str, int]]]:
        return [(a["data"], a["to"]) for a in self.args("dgram.send")]


def codes(caplog: Any) -> list[str]:
    """Коды строк журнала резерва по порядку."""
    return [str(r.args[0]) for r in caplog.records if r.name == LOGGER and isinstance(r.args, tuple) and r.args]


def lines(caplog: Any, code: str) -> list[tuple[Any, ...]]:
    """Аргументы строк журнала с кодом `code`."""
    return [r.args for r in caplog.records
            if r.name == LOGGER and isinstance(r.args, tuple) and r.args and r.args[0] == code]


def make(*, line: str = "a", voters: bool = True, lead: Any = None, dgram: Any = None, clock: Any = None) -> Rig:
    """Сервер линии `line` с включённым кворумом и основным интерфейсом; сокет ответчика ещё не открыт."""
    rig = Rig(clock=clock if clock is not None else FakeClock(), lead=lead if lead is not None else fake(LeadDoor),
              host=fake(QuorumHost), peers=fake(peers_api.Api), dgram=dgram if dgram is not None else fake(Dgram),
              voters=fake(VoterTurn) if voters else None)
    routes: list[tuple[Any, str, Callable[..., Any]]] = [(rig.host, "socket", rig._socket),
                                                         (rig.peers, "ifaces", rig._ifaces)]
    if lead is None:
        routes += [(rig.lead, "st_part", rig._st_part), (rig.lead, "wait_s", rig._wait_s),
                   (rig.lead, "due", rig._due), (rig.lead, "probe_in", rig._probe_in)]
    if dgram is None:
        routes += [(rig.dgram, "adopt", rig._adopt), (rig.dgram, "send", rig._send), (rig.dgram, "recv", rig._recv),
                   (rig.dgram, "close", rig._close)]
    if voters:
        routes += [(rig.voters, "wait_s", rig._v_wait), (rig.voters, "turn", rig._v_turn),
                   (rig.voters, "close", rig._v_close)]
    for owner, op, fn in routes:
        owner.answer_with(op, fn)
    rig.pair(line)
    rig.responder = Responder(rig.lead, rig.host, rig.peers, rig._net, rig.clock.monotonic, rig._ifindex)
    rig.sockets = Sockets(rig.lead, rig.responder, rig.voters)
    return rig


__all__ = ["IFACE", "INDEX", "LOGGER", "PORT", "Rig", "SRC_PORT", "Stop", "codes", "host_refused", "lines", "make",
           "quo", "reply_to"]
