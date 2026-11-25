"""_own.py — стенд своих голосующих стороны сервера: `OwnVoters` (или сборка `build_socks`) над подставными соседями.

Сторона лидера, сторона хоста, сессия, шов отметки удержания и шов датаграмм — подставные по договорам; за ними мир
стенда: раздел `quo` своего `st` (`pair`), предложенный состав (`members`), `st` второй стороны (`peer`), по объекту
`Net` на каждый вызов `net()` — сокет одного зонда с очередью ждущих датаграмм и перечнем попыток отправки. Имя
интерфейса сокет получает по порядку создания: сторона голосующих заводит их по алфавиту имён желаемого. Каждый вызов
соседа пишется в `log` до исхода — сорвавшийся тоже; `breaks("host.socket")` — вызов с этого места бросает (с числом —
столько раз), `mends` — снова отвечает.

`reply(name)` кладёт в сокет интерфейса настоящий ответ на последнюю пробу, `seeing(name)` доводит голосующего до
`see`, `settle(name)` — до `see` без ожидаемого ответа. `watched(caplog)` — тело общей проверки модулей тестов: ни одна
строка журнала не несёт ключей желаемых зондов теста.
"""
from __future__ import annotations

import base64
import itertools
import logging
import math
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers import model as peers_model
from awgbot.agent.quorum.model import Timing
from awgbot.agent.reserve.quorum.api import Dgram, QuorumHost
from awgbot.agent.reserve.quorum.lead_side import LeadSide
from awgbot.agent.reserve.quorum.model import PROBE_JITTER
from awgbot.agent.reserve.quorum.own_voter import OwnVoters
from awgbot.agent.reserve.quorum.probe_model import OwnView, WantedProbe, probe_iface
from awgbot.agent.reserve.quorum.sock_build import build_socks
from awgbot.agent.reserve.quorum.sock_model import HoldMark, LeadOwn, LeadPort
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.wire.pair import st as st_wire
from awgbot.agent.wire.quorum import addrs as qaddrs
from awgbot.agent.wire.quorum import probe as probe_wire
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.core.zone import model as zone_model
from awgbot.proto.types import IfName, Port
from tests5.kit import FakeClock, fake
from tests5.kit.neighbour import fake_call
from tests5.reserve.qsock._make import LOGGER, PORT, Stop, codes, host_refused, lines

_pm: Any = peers_model
_sw: Any = st_wire
_qa: Any = qaddrs
_pw: Any = probe_wire
_zm: Any = zone_model

H = "awgqbh"                             # к ответчику второго сервера
R = "awgqar"                             # к своему клону у него
H_PORT = 8791
PROBE_H = _qa.node_addr("b", "a")
RESP_B = _qa.responder_addr("b")
RESP_A_CLONE = _qa.responder_addr("a", clone=True)
INFO = _pw.ProbeInfo(hs=3, flow=True, at="2026-01-15T12:00:00+03:00")

_T = Timing()
PROBE_S, REPLY_S, RESEND_S, RESEND_N = _T.probe_s, _T.reply_s, _T.resend_s, _T.resend_n
SPREAD = (1 - PROBE_JITTER, 1 + PROBE_JITTER)
STEP = PROBE_S * SPREAD[0]               # интервал плановой пробы стенда: разброс отдаёт нижнюю границу
KEYS: set[str] = set()                   # ключи желаемых зондов теста


def key(n: int) -> str:
    k = base64.b64encode(bytes([n]) * 32).decode()
    KEYS.add(k)
    return k


def quo(l: str = "a", g: int = 1, port: int = PORT) -> Any:
    return _sw.StQuo(l=l, g=g, members=("a", "b"), active=True, why=(), port=port, tm=Timing().digits())


def peer_st(quorum: Any = None) -> Any:
    return _sw.St(ready=True, name="Beta", version="5.0.0", gen=2, ports=(51820,), host="203.0.113.5", you="",
                  admin=(), admin_opened=False, gw=True, tg_path=False, out="home", inn="idle", ep="",
                  pkg=_sw.StPkg(gen=0, fp=""), healthy=True, can_return=True, online=0, mem_free=0, quo=quorum)


def _want(l: Any, target: Any, addr: str, resp: str, port: int | None, n: int) -> Any:
    probe = _zm.Probe(addr=addr, priv=key(n), opts=(), peer_pub=key(n + 1), psk=key(n + 2), allowed=resp,
                      endpoint="203.0.113.5:51820")
    return WantedProbe(name=probe_iface(l, target), l=l, target=target, probe=probe,
                       port=None if port is None else Port(port))


def want_h(port: int | None = H_PORT, *, addr: str | None = None, n: int = 1) -> Any:
    return _want("b", "h", addr or PROBE_H, RESP_B, port, n)


def want_r(*, n: int = 4) -> Any:
    return _want("a", "r", _qa.node_addr("a", "a"), RESP_A_CLONE, None, n)


def lead_fits(x: LeadSide) -> LeadPort:
    """Проверка типов: сторона лидера годится аргументом сборки сокетов."""
    return x


def view_fits(x: OwnVoters) -> OwnView:
    """Проверка типов: чтение взгляда — шов стороны зондов."""
    return x.view


@dataclass
class Net:
    """Мир за подставным швом одного сокета."""
    rig: "Rig"
    dgram: Any
    name: str = ""
    fd: int | None = None
    send_out: bool = True
    src: tuple[str, int] = (RESP_B, PORT)                # откуда пришли ждущие датаграммы
    on_recv: Callable[[float], None] | None = None
    queue: list[bytes] = field(default_factory=list)
    tried: list[tuple[bytes, tuple[str, int], float]] = field(default_factory=list)   # датаграмма, куда, когда
    recvs: list[float] = field(default_factory=list)
    closes: int = 0

    def _adopt(self, fd: int) -> None:
        self.rig._note("net.adopt", f"net.adopt:{self.name}", net=self, fd=fd)
        self.fd = fd

    def _send(self, data: bytes, to: tuple[str, int]) -> bool:
        self.tried.append((data, to, self.rig.clock.monotonic()))
        self.rig._note("net.send", f"net.send:{self.name}", net=self, data=data, to=to)
        return self.fd is not None and self.send_out

    def _recv(self, timeout: float) -> tuple[bytes, tuple[str, int]] | None:
        self.recvs.append(timeout)
        if self.on_recv is not None:
            self.on_recv(timeout)
        self.rig._note("net.recv", f"net.recv:{self.name}", net=self, timeout=timeout)
        if self.fd is None or not self.queue:
            return None
        return self.queue.pop(0), self.src

    def _close(self) -> None:
        self.closes += 1
        self.fd = None
        self.rig._note("net.close", net=self)


@dataclass
class Rig:
    clock: Any
    lead: Any
    host: Any
    session: Any
    hold: Any
    voters: Any = None
    socks: Any = None
    peers: Any = None
    st: Any = None
    members: Any = None
    peer: Any = None
    say_out: bool = True
    hold_out: bool = True
    on_say: Callable[[], Any] | None = None
    on_net: Callable[[], Any] | None = None              # зовётся перед выдачей шва датаграмм новому сокету
    on_probe: Callable[[Any], Any] | None = None         # ответ машины лидера на пробу чужого голосующего
    want: dict[Any, Any] = field(default_factory=dict)
    nets: list[Net] = field(default_factory=list)
    by_name: dict[str, Net] = field(default_factory=dict)
    spreads: list[tuple[float, float]] = field(default_factory=list)
    fail: dict[str, list[Any]] = field(default_factory=dict)
    log: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    start: int = 0
    _numbers: Iterator[int] = field(default_factory=lambda: itertools.count(100))

    # ── мир за подставными соседями ──────────────────────────────────────────
    def _note(self, what: str, *also: str, **args: Any) -> None:
        self.log.append((what, args))
        for k in (what, *also):
            slot = self.fail.get(k)
            if slot is None:
                continue
            if slot[1] is not None:
                slot[1] -= 1
                if slot[1] <= 0:
                    del self.fail[k]
            raise slot[0]

    def _st_part(self) -> Any:
        self._note("lead.st_part")
        return self.st

    def _proposed(self) -> Any:
        self._note("lead.proposed")
        return self.members

    def _probe_sent(self, sent: bool) -> str:
        self._note("lead.probe_sent", sent=sent)
        return ""

    def _probe_in(self, p: Any) -> Any:
        self._note("lead.probe_in", p=p)
        return self.on_probe(p) if self.on_probe is not None else None

    def _socket(self, purpose: str, addr: str, port: int | None = None, iface: str | None = None) -> int:
        self._note("host.socket", f"host.socket:{addr}", purpose=purpose, addr=addr, port=port, iface=iface)
        return next(self._numbers)

    def _say(self, word: Any) -> bool:
        self.log.append(("session.say", dict(word=word)))
        if self.on_say is not None:
            self.on_say()
        self._note("session.said")
        return self.say_out

    def _peer_st(self) -> Any:
        self._note("session.peer_st")
        return self.peer

    def _hold(self, now: float) -> bool:
        self._note("hold", now=now)
        return self.hold_out

    def _spread(self, lo: float, hi: float) -> float:
        self.spreads.append((lo, hi))
        self._note("spread")
        return lo

    def _net(self) -> Any:
        if self.on_net is not None:
            self.on_net()
        net = Net(self, fake(Dgram))
        for op, fn in (("adopt", net._adopt), ("send", net._send), ("recv", net._recv), ("close", net._close)):
            net.dgram.answer_with(op, fn)
        self.nets.append(net)
        return net.dgram

    # ── мир вокруг ───────────────────────────────────────────────────────────
    def pair(self, l: str = "a") -> None:
        self.st = quo(l)

    def wants(self, *wants: Any) -> None:
        self.want = {w.name: w for w in wants}

    def breaks(self, what: str, error: BaseException | None = None, times: int | None = None) -> None:
        self.fail[what] = [error or RuntimeError("DUMMY"), times]

    def mends(self, what: str) -> None:
        self.fail.pop(what, None)

    def shift(self, seconds: float) -> None:
        self.clock.shift(seconds=seconds)

    def tick(self) -> None:
        """Такт с нынешним желаемым; сокеты, заведённые им, получают имена интерфейсов."""
        before, had = len(self.nets), set(self.voters.names())
        self.voters.probe_tick(dict(self.want))
        fresh, names = self.nets[before:], sorted(self.want)
        if len(fresh) != len(names):
            names = [n for n in names if n not in had]
        assert len(fresh) in (0, len(names)), "сокетов заведено не по числу новых голосующих"
        for net, name in zip(fresh, names):
            net.name = str(name)
            self.by_name[str(name)] = net

    def turn(self) -> None:
        self.voters.turn()

    def net(self, name: str = H) -> Net:
        return self.by_name[name]

    def reply(self, name: str = H, *, l: str | None = None, s: int | None = None, e: int = 0) -> Any:
        """Настоящий ответ на последнюю пробу интерфейса ждёт в его сокете."""
        p = self.probes(name)[-1]
        r = _pw.Reply(l or p.l, p.g, e, "lead", p.s if s is None else s, 2, 3, INFO)
        self.net(name).queue.append(r.encode())
        return r

    def seeing(self, name: str = H) -> None:
        """Два ответа подряд: взгляд `see`, проба с ним только что ушла и ждёт ответа."""
        self.reply(name)
        self.turn()
        self.shift(RESEND_S)
        self.turn()
        self.reply(name)
        self.turn()
        assert self.voters.view(IfName(name)) == "see"

    def settle(self, name: str = H) -> None:
        """Взгляд `see`, ответ на последнюю пробу пришёл: впереди только плановая проба."""
        self.seeing(name)
        self.reply(name)
        self.turn()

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

    def flags(self) -> list[bool]:
        """Что сказано стороне лидера о пробах: ушла ли."""
        return [a["sent"] for a in self.args("lead.probe_sent")]

    def said(self) -> list[Any]:
        """Слова второй стороне с начала теста."""
        return [args["word"] for w, args in self.log if w == "session.say"]

    def probes(self, name: str = H) -> list[Any]:
        """Пробы интерфейса по порядку попыток отправки."""
        return [_pw.Probe.parse(data) for data, _, _ in self.net(name).tried]

    def moment(self) -> str:
        return str(self.clock.clock.moment())


def watched(caplog: Any) -> Iterator[None]:
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    KEYS.clear()
    yield
    text = caplog.text
    assert not [k for k in KEYS if k in text], "ключ зонда в строке журнала"


def make(*wants: Any, line: str = "a", build: bool = False) -> Rig:
    """Сервер пары линии `line`: её `st` называет состав поколения 4, свой предложенный состав — поколения 6; такта
    ещё не было. `build` — сборкой `build_socks`: первый сокет стенда — ответчика, его ожидание сдвигает часы."""
    rig = Rig(clock=FakeClock(), lead=fake(LeadPort if build else LeadOwn), host=fake(QuorumHost),
              session=fake(Session), hold=fake_call(HoldMark))
    routes: list[tuple[Any, str, Callable[..., Any]]] = [
        (rig.lead, "st_part", rig._st_part), (rig.lead, "proposed", rig._proposed),
        (rig.lead, "probe_sent", rig._probe_sent), (rig.host, "socket", rig._socket),
        (rig.session, "say", rig._say), (rig.session, "peer_st", rig._peer_st)]
    rig.hold.answer_with(rig._hold)
    rig.pair(line)
    rig.members = MembersForm(l="a", g=6, members=("a", "b", "a1"))
    rig.peer = peer_st(quo("b", g=4))
    rig.wants(*wants)
    if build:
        rig.peers = fake(peers_api.Api)
        rig.peers.answer_with("ifaces", lambda: [_pm.Iface(name="awg0", role="main", subnet="10.8.1.0/24", port=443,
                                                           declared=None)])
        routes += [(rig.lead, "wait_s", lambda: None), (rig.lead, "due", lambda: None),
                   (rig.lead, "probe_in", rig._probe_in)]
    for owner, op, fn in routes:
        owner.answer_with(op, fn)
    if build:
        rig.socks = build_socks(rig.host, rig.peers, rig.session, rig.clock.clock, rig.clock.monotonic, rig._spread,
                                rig._net, lead=rig.lead, ifindex=lambda name: 7)
        rig.voters = rig.socks.voters
        resp = rig.nets[0]
        resp.name = "resp"
        # срок ожидания округляется вверх до шага часов стенда: иначе срок машины остался бы на волосок впереди
        resp.on_recv = lambda t: rig.clock.shift(microseconds=math.ceil(t * 1_000_000))
    else:
        rig.voters = OwnVoters(rig.lead, rig.host, rig.session, rig.clock.clock, rig.clock.monotonic, rig._spread,
                               rig._net)
    return rig


def up(*wants: Any, line: str = "a") -> Rig:
    """Стенд после первого такта."""
    rig = make(*wants, line=line)
    rig.tick()
    return rig


__all__ = ["H", "H_PORT", "INFO", "KEYS", "LOGGER", "PORT", "PROBE_H", "PROBE_S", "R", "REPLY_S", "RESEND_N",
           "RESEND_S", "RESP_A_CLONE", "RESP_B", "Rig", "SPREAD", "STEP", "Stop", "codes", "host_refused", "key",
           "lead_fits", "lines", "make", "peer_st", "quo", "up", "view_fits", "want_h", "want_r", "watched"]
