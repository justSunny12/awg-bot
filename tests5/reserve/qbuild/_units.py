"""_units.py — стенд общей части стороны лидера сервера: четыре тела порознь над подставными соседями.

Соседи — `fake(Протокол)` по договорам; за ними стоит мир стенда — поля `Rig`: ответ `st_part` (`st`), предложенный
состав, отъезд, счёт, взгляды и возраст проб, роль ответчика, строка автомата лидера (`lv`), эпоха, точки шлюзов,
адреса (`srv_ep` каналов, `ext_ip` линков, `peer_ip`). Швы теста: `rig.breaks("st_part")` — источник бросает, `mends` —
снова отвечает; `rig.gw_broken` — слоты, чей `slots.say` бросает. Часы стоят (`FakeClock`), монотонные — над ними.

`watched(caplog)` — тело общей проверки модулей тестов: после теста ни одна строка журнала не несёт закрытых и общих
ключей выданных зондов и `y` точек.
"""
from __future__ import annotations

import base64
import logging
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterator

from awgbot.agent.quorum.model import Tally, Timing
from awgbot.agent.reserve.fsm.views import LeadView
from awgbot.agent.reserve.pair.store import model as store_model
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.quorum.card import Card
from awgbot.agent.reserve.quorum.gw_views import GwViews
from awgbot.agent.reserve.quorum.pause import Pause
from awgbot.agent.reserve.quorum.probe_model import Addrs
from awgbot.agent.reserve.quorum.section import QuoSections
from awgbot.agent.reserve.quorum.serve_model import LeadReads, PointOf, ProbeFor
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots import model as slots_model
from awgbot.agent.wire.gwchan.doc import QuorumPoint
from awgbot.agent.wire.pair import st as st_wire
from awgbot.agent.wire.quorum import addrs as qaddrs
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.nodes import parse_node
from tests5.kit import FakeClock, fake
from tests5.kit.neighbour import fake_call

LOGGER = "awgbot.agent.reserve"
RIGS: list["Rig"] = []

MEMBERS = ("a", "b", "a1", "a2")
PEER_HOST = "203.0.113.5"                # куда ведёт зонд `h`, когда хост не назван
LEAD_OPS = ("st_part", "proposed", "away", "tally", "views", "ages", "role")

_sm: Any = slots_model
_sw: Any = st_wire
_qw: Any = words
_pm: Any = store_model


def key(n: int) -> str:
    return base64.b64encode(bytes([n]) * 32).decode()


def st_quo(l: str = "a", **kw: Any) -> Any:
    body: dict[str, Any] = dict(l=l, g=3, members=MEMBERS, active=True, why=(), port=8790, tm=Timing().digits())
    body.update(kw)
    return _sw.StQuo(**body)


def point(slot: int, gen: int = 1) -> QuorumPoint:
    """Точка шлюза по форме раздела: `y` — 16 байт hex."""
    return QuorumPoint(x=slot + 2, y=(bytes([0xC0 + slot + gen]) * 16).hex(), q_gen=gen, qf="ab" * 8)


@dataclass
class Rig:
    clock: FakeClock
    lead: Any
    probes: Any
    point_of: Any
    session: Any
    slots: Any
    addrs: Any
    store: Any
    # ── мир вокруг ───────────────────────────────────────────────────────────
    st: Any = None
    proposed: Any = None
    away: bool = False
    tally: Any = None
    views: dict[str, str] = field(default_factory=dict)
    ages: dict[str, float] = field(default_factory=dict)
    role: Any = "lead"
    lv: Any = None
    epoch: int = 7
    peer: Any = None
    points: dict[int, QuorumPoint] = field(default_factory=dict)
    srv_ep: dict[int, str] = field(default_factory=dict)
    ext_ip: dict[int, str] = field(default_factory=dict)
    peer_ip: str | None = None
    no_probe: set[str] = field(default_factory=set)
    session_up: bool = True
    gw_up: bool = True
    gw_broken: set[int] = field(default_factory=set)
    broken: set[str] = field(default_factory=set)
    issued: dict[tuple[str, str], Any] = field(default_factory=dict)
    lv_calls: int = 0
    back_seen: Any = None                # счёт стороны кандидата своей линии в отъезде
    back_calls: int = 0
    # ── тела ─────────────────────────────────────────────────────────────────
    gw: Any = None
    sections: Any = None
    pause: Any = None
    card: Any = None

    # ── швы ──────────────────────────────────────────────────────────────────
    def breaks(self, *names: str) -> None:
        self.broken.update(names)

    def mends(self, *names: str) -> None:
        self.broken.difference_update(names)

    def _trip(self, name: str) -> None:
        if name in self.broken:
            raise RuntimeError("DUMMY")

    def _back(self) -> Any:
        self.back_calls += 1
        return self.back_seen

    def put(self, **kw: Any) -> None:
        """Правка ответа `st_part`."""
        self.st = replace(self.st, **kw)

    def pair(self, role: str = "inviter") -> None:
        self.peer = _pm.Peer(name="Beta", host="198.51.100.7", link="awgpair0", cidr="192.0.2.0/30", pair_port=51820,
                             peer_port=51821, role=role, bot="beta_bot", created=self.clock.moment())

    def unpair(self) -> None:
        self.peer = None

    # ── ответы соседей ───────────────────────────────────────────────────────
    def _lead_read(self, op: str) -> Callable[[], Any]:
        def read() -> Any:
            self._trip(op)
            value = getattr(self, "st" if op == "st_part" else op)
            return dict(value) if isinstance(value, dict) else value
        return read

    def _peer(self, cur: Any = None) -> Any:
        return self.peer

    def _probe(self, node: str, target: str, host: str | None = None) -> Any:
        if target in self.no_probe:
            return None
        line = self.st.l
        n = parse_node(node)[1] + (0x20 if target == "r" else 0)
        params = _qw.ProbeParams(addr=qaddrs.node_addr(line, node), priv=key(0x10 + n),
                                 opts=(_qw.AwgOpt("Jc", "4"), _qw.AwgOpt("H1", "77")), peer_pub=key(0x50 + n),
                                 psk=key(0x90 + n), allowed=qaddrs.responder_addr(line, clone=(target == "r")),
                                 endpoint=f"{host or PEER_HOST}:51820")
        self.issued[(node, target)] = params
        return params

    def _point(self, slot: int) -> QuorumPoint | None:
        self._trip("point")
        return self.points.get(slot)

    def _epoch(self) -> int:
        self._trip("epoch")
        return self.epoch

    def _lead_view(self) -> Any:
        self.lv_calls += 1
        self._trip("lead_view")
        return self.lv

    def _say(self, word: Any) -> bool:
        self._trip("say")
        return self.session_up

    def _gw_say(self, slot: int, kind: str, body: Any) -> bool:
        if slot in self.gw_broken:
            raise RuntimeError("DUMMY")
        return self.gw_up

    def _channel(self, slot: int) -> Any:
        self._trip("channel")
        return _sm.Channel(slot=slot, online=True, link_fresh=None, since=None, seen_at=None, ever=True,
                           has_snap=False, snapshot_at=None, version="5.0.0", awg_generation=2, outdated=False,
                           other=None, clock_skew=None, egress_ok=None, lan_addr=None, bot=None, no_bot=False,
                           bot_removable=False, attn=None, srv_ep=self.srv_ep.get(slot), fault=None)

    def _link(self, slot: int) -> Any:
        self._trip("link")
        rekey = _sm.Rekey(stage="", since=None, print="", auto="", busy=False)
        return _sm.Link(slot=slot, iface=f"awglink{slot}", port=7000 + slot, cidr=f"192.0.2.{4 * slot}/30",
                        server_addr=f"192.0.2.{4 * slot + 1}", gateway_addr=f"192.0.2.{4 * slot + 2}", ok=None,
                        handshake_at=None, ext_ip=self.ext_ip.get(slot), port_live=None, ping=None,
                        ping_failed=False, rekey=rekey, i1=_sm.I1(state="set", tries=0, next_at=None))

    def _peer_ip(self) -> str | None:
        self._trip("peer_ip")
        return self.peer_ip

    # ── чтения стенда ────────────────────────────────────────────────────────
    def peer_said(self) -> list[Any]:
        """Слова второму серверу по порядку (и те, чья отправка сорвалась)."""
        return [c["word"] for c in self.session.calls_of("say")]

    def gw_said(self) -> list[tuple[int, str, dict[str, Any]]]:
        return [(c["slot"], c["kind"], dict(c["body"])) for c in self.slots.calls_of("say")]

    def asked(self) -> tuple[int, int]:
        """Сколько раз спрошены источники адресов общих сетей: (второй сервер, линки слотов)."""
        return len(self.addrs.calls_of("peer_ip")), len(self.slots.calls_of("link"))

    def secrets(self) -> set[str]:
        out = {p.y for p in self.points.values()}
        for params in self.issued.values():
            out.update((params.priv, params.psk, params.peer_pub))
        return {s for s in out if s}


def codes(caplog: Any) -> list[str]:
    """Коды строк журнала резерва по порядку."""
    return [str(r.args[0]) for r in caplog.records if r.name == LOGGER and isinstance(r.args, tuple) and r.args]


def lines(caplog: Any, code: str) -> list[tuple[Any, ...]]:
    """Аргументы строк журнала с кодом `code`."""
    return [r.args for r in caplog.records
            if r.name == LOGGER and isinstance(r.args, tuple) and r.args and r.args[0] == code]


def watched(caplog: Any) -> Iterator[None]:
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    RIGS.clear()
    yield
    text = caplog.text
    assert not [rig for rig in RIGS for s in rig.secrets() if s in text], "секрет в строке журнала"


def make(*, role: str | None = "inviter") -> Rig:
    """Сервер пары линии `a` (пригласивший) с действующим составом из двух серверов и шлюзов слотов 1 и 2; `role` —
    `None`: пары нет."""
    clock = FakeClock()
    rig = Rig(clock=clock, lead=fake(LeadReads), probes=fake(ProbeFor), point_of=fake_call(PointOf),
              session=fake(Session), slots=fake(slots_api.Api), addrs=fake(Addrs), store=fake(PairStore))
    rig.st = st_quo()
    rig.tally = Tally(yes=(), no=(), silent=())
    rig.lv = LeadView(state="leading", fenced=None, adopted=0, armed=True, tie_since=None)
    if role is not None:
        rig.pair(role)
    for op in LEAD_OPS:
        rig.lead.answer_with(op, rig._lead_read(op))
    rig.probes.answer_with("probe_for", rig._probe)
    rig.point_of.answer_with(rig._point)
    rig.session.answer_with("say", rig._say)
    rig.slots.answer_with("say", rig._gw_say)
    rig.slots.answer_with("channel", rig._channel)
    rig.slots.answer_with("link", rig._link)
    rig.addrs.answer_with("peer_ip", rig._peer_ip)
    rig.store.answer_with("peer", rig._peer)
    rig.gw = GwViews(rig.store, clock.clock)
    rig.sections = QuoSections(rig.lead, rig.probes, rig.point_of, rig.slots, rig._epoch)
    rig.pause = Pause(rig.lead, rig.session, rig.slots, clock.clock, clock.monotonic)
    rig.card = Card(rig.lead, rig.gw, rig.addrs, rig.slots, clock.clock, clock.monotonic, lead_view=rig._lead_view,
                    back=rig._back)
    RIGS.append(rig)
    return rig


__all__ = ["LOGGER", "MEMBERS", "PEER_HOST", "RIGS", "Rig", "codes", "key", "lines", "make", "point", "st_quo",
           "watched"]
