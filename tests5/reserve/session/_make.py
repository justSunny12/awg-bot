"""Подъём сеанса канала пары и гостевого канала (`reserve/session`) для тестов.

Сборка — по договору (`session/api.py`, раздел «Сборка», и докстрока `session/build.py`): одна на оба,
`build(engine, kernel, store, compat, keys, pairing, pair_host, host, parts, own, routes, peers, slots, zone, quorum,
settings, events, net, clock, mono, rnd) -> (Session, GuestLink)`. Что стенд решает сам (на стыке правится только этот
файл):

1. `engine` — настоящий движок автоматов (`fsm/machines.Machines`) над временной базой с таблицами каркаса
   (`fsm/store.TABLES`); автомат `session` и исполнителей `PairSay`, `GwSay` регистрирует сборка. Соседние автоматы,
   чьи проекции читает сеанс, стенд ставит игрушечными: `pair` (`PairView` — поле `Rig.pair_view`; события
   `session:*` ему стенд не разбирает) и `in` (`InView` — `Rig.in_view`). Шаг старта модуля (`Engine.start()`) стенд
   делает после сборки, как шаг `reserve.start`.
2. Соседи — `fake(протокол)` обвязки: `pairing.role()` — роль стенда (без пары и сопряжения — `None`),
   `pairing.pairing_link()` — `None`, пока тест не начал сопряжение (`Rig.pairing_with`); `own.own_ip()` — `OWN`;
   `slots.list()` — пусто (тесты шлюзов задают свои слоты); `zone.sides()` — одна сторона, `zone.side_psk` — `PSK`.
3. `rnd` — 0,5 (середина сдвига: шаг без сдвига); `mono` — подставные монотонные часы (`FakeClock.monotonic`).
4. Сеть — `_pipe.Net` в памяти; адрес второй стороны соединения (`Conn.peer_addr`) — адрес, с которого тест
   набирает (по умолчанию — адрес второй стороны /30 линка пары).
"""
from __future__ import annotations

import base64
import importlib
import threading
from dataclasses import dataclass, field, replace
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.host.errors import HostRefusal, HostRefused
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import LinkLive
from awgbot.agent.reserve.fsm import store as fsm_store
from awgbot.agent.reserve.fsm.machines import Machines
from awgbot.agent.reserve.fsm.table import Event, MachineSpec, Row
from awgbot.agent.reserve.fsm.views import CandView, InView, PairView, SessionView
from awgbot.agent.reserve.model import SETTINGS as RESERVE_SETTINGS
from awgbot.agent.reserve.pair.api import PairHost, Pairing
from awgbot.agent.reserve.pair.compat.api import Compat
from awgbot.agent.reserve.pair.keys.api import Keys
from awgbot.agent.reserve.pair.model import PairingLink
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.pair.store.model import Addrs
from awgbot.agent.reserve.pair.store.model import Peer as PeerRow
from awgbot.agent.reserve.quorum.api import Quorum
from awgbot.agent.reserve.session import api as session_api
from awgbot.agent.reserve.session.model import RECONNECT_JITTER, RECONNECT_S, StAbout, StMoves
from awgbot.agent.reserve.zone.api import Zone
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import CHANNEL_PORT as SLOT_CHANNEL_PORT
from awgbot.agent.wire import keys as wire_keys
from awgbot.agent.wire.pair import words
from awgbot.agent.wire.pair.st import St, StPkg
from awgbot.agent.wire.pair.words import PairHello, ZoneSide
from awgbot.core.link.model import PairState
from awgbot.proto.release import LINE, VERSION
from tests5.kit import DictConf, EventLog, FakeClock, fake
from tests5.kit import kernel_db
from tests5.reserve.fsm._make import Data, initial, rule

from ._pipe import FACT_S, QUIET_S, WAIT_S, MonoStop, Net, Peer, wait
from ._peer import GwSide, Side

DECLARED = tuple(d for d in RESERVE_SETTINGS if not d.secret) + (SLOT_CHANNEL_PORT,)
SETTINGS: dict[str, object] = {"reserve.pair_channel_port": 8788, "reserve.suspect_seconds": 40,
                               "reserve.probe_seconds": 15, "app.routing.link_channel_port": 8787}
SUSPECT_S, PROBE_S = 40, 15

# данные-заглушки: ключи собраны в коде словом DUMMY, адреса — документационные сети
KEY = b"DUMMY-PAIR-CHANNEL-KEY-32-BYTES!"
OTHER_KEY = b"DUMMY-FOREIGN-CHANNEL-KEY-32-BY!"
PAIRING_KEY = b"DUMMY-PAIRING-SESSION-KEY-32-BY!"
PEER = "Beta"
LINK = "awgp0"
CIDR = "198.51.100.4/30"
ACCEPTOR4, INVITER4 = words.pair_hosts(CIDR)            # принявший — первый хост /30, пригласивший — второй
STRANGER4 = "198.51.100.66"                             # адрес внутри линка, не вторая сторона /30
PORT = 8788
OWN = "203.0.113.20"                                    # собственный адрес этого сервера для пользователей
CONF_EP = "203.0.113.7:51831"                           # адрес второй стороны в конфиге линка
KERNEL_EP = "203.0.113.8:51831"                         # где ядро видит её сейчас
ADMIN = ({"p": "telegram", "s": "100000001", "h": "admin_one"},)
PSK = base64.b64encode(b"DUMMY-GUEST-LINK-PSK-32-BYTES!!!").decode()
GW_SLOT = 3
ZONE_SIDE = ZoneSide(slot=GW_SLOT, pub=base64.b64encode(b"\x22" * 32).decode(), host=OWN, port=51900,
                     cidr="198.51.100.8/30", chan=8787, obf=())
INVITE_CIDR = "198.51.100.12/30"                        # /30 линка приглашения
INVITE_ACCEPTOR4, INVITE_INVITER4 = words.pair_hosts(INVITE_CIDR)
PAIR_ID = "0123456789abcdef"

ROUTED = tuple(k for k in words.KINDS if k not in ("hello", "need_release", "ack", "ping", "pong"))


def refusal(op: str = "peers.link_live", code: str = "failed", why: str = "read") -> HostRefused:
    return HostRefused(HostRefusal(op=op, code=code, why=why))   # type: ignore[arg-type]


def newer(line: str) -> str:
    """Старшая из двух линий («5.1.0» против «5.0.0»)."""
    return max(line, LINE, key=lambda v: tuple(int(x) for x in v.split(".")))


def pair_hello(**kw: Any) -> PairHello:
    """`pair_hello` принявшего (её собирает память сопряжения; стенду — образец по словарю)."""
    base = PairHello(pair=PAIR_ID, eph="ab" * 32, name="Alpha", version=VERSION, line=LINE, gen=2, ports=(51820,),
                     bot="alpha_bot", gw=True)
    return replace(base, **kw)


class Route:
    """Приёмник слова подпакета по протоколу `Route`: копит слова и номера сессий, может отказать исключением."""

    def __init__(self, kind: str, log: list[tuple[str, Any]], lock: threading.Lock) -> None:
        self.kind = kind
        self._log, self._lock = log, lock
        self.calls: list[Any] = []
        self.sids: list[str] = []
        self.error: BaseException | None = None
        self.hook: Callable[[Any], None] | None = None

    def __call__(self, word: Any, sid: str) -> None:
        with self._lock:
            self.calls.append(word)
            self.sids.append(sid)
            self._log.append((self.kind, word))
        if self.hook is not None:
            self.hook(word)
        if self.error is not None:
            raise self.error


def about(**kw: Any) -> StAbout:
    base = StAbout(ready=True, name="Alpha", gen=2, ports=(51820,), host=OWN, admin=ADMIN, admin_opened=False,  # type: ignore[arg-type]
                   gw=True, tg_path=False, online=3, mem_free=512)
    return replace(base, **kw)


def moves(**kw: Any) -> StMoves:
    return replace(StMoves(out="home", inn="idle", ep="", healthy=True, can_return=True), **kw)


def peer_st(**kw: Any) -> St:
    """`st` второй стороны (её линия — своя у теста, выпуск — тот же)."""
    base = St(ready=True, name=PEER, version=VERSION, gen=2, ports=(51830,), host="beta.example.org", you="",
              admin=ADMIN, admin_opened=False, gw=True, tg_path=False, out="home", inn="idle", ep="",  # type: ignore[arg-type]
              pkg=StPkg(gen=0, fp=""), healthy=True, can_return=True, online=0, mem_free=0)
    return replace(base, **kw)


@dataclass
class Rig:
    tmp_path: Path
    kernel: Kernel
    clock: FakeClock
    events: EventLog
    engine: Machines
    conf: DictConf
    store: Any
    compat: Any
    keys: Any
    pairing: Any
    pair_host: Any
    host: Any
    parts: Any
    own: Any
    peers: Any
    slots: Any
    zone: Any
    quorum: Any
    routes: dict[str, Route]
    routed: list[tuple[str, Any]]
    stop: MonoStop
    net: Net
    role: str
    pair_view: PairView
    in_view: InView | None
    session: Any = None
    guest: Any = None
    cand_view: CandView | None = CandView(state="off", taking=None, tie_since=None, code_open=False, code_since=None,
                                          code_by=None, tries_left=0)
    rx: int | None = 1000                     # счётчик приёма линка пары; None — `link_live` отказывает
    handshake_age: int | None = 30            # секунд с рукопожатия; None — рукопожатия не было
    kernel_ep: str | None = KERNEL_EP
    conf_ep: str | None = CONF_EP
    link_up: bool = True
    rekey: bool = False
    pair_events: list[Event] = field(default_factory=list)
    runners: list["Runner"] = field(default_factory=list)

    # ── сценарий ─────────────────────────────────────────────────────────────
    def set(self, who: Any, op: str, value: Any) -> "Rig":
        who.reset(op).answer(op, value)
        return self

    def unpaired(self) -> "Rig":
        self.set(self.store, "peer", None)
        self.set(self.store, "paired", False)
        self.set(self.store, "link", None)
        self.set(self.store, "addrs", None)
        self.set(self.store, "peer4", None)
        self.set(self.store, "self4", None)
        self.set(self.store, "peer_name", "")
        self.set(self.pairing, "role", None)
        return self

    def pairing_with(self, *, hello: PairHello | None = None) -> PairingLink:
        """Сопряжение идёт (строки пары нет): роль стенда по приглашению, ключ сессии сопряжения, у принявшего — его
        `pair_hello`."""
        self.unpaired()
        self.set(self.pairing, "role", self.role)
        link = PairingLink(addr=INVITE_INVITER4, port=PORT, key=PAIRING_KEY,     # type: ignore[arg-type]
                           hello=(hello or pair_hello()) if self.role == "acceptor" else None)
        self.set(self.pairing, "pairing_link", link)
        self.pair_view = replace(self.pair_view, state="connected" if self.role == "acceptor" else "waiting",
                                 confirmed=False)
        return link

    @property
    def self4(self) -> str:
        return INVITER4 if self.role == "inviter" else ACCEPTOR4

    @property
    def peer4(self) -> str:
        return ACCEPTOR4 if self.role == "inviter" else INVITER4

    def side(self, key: bytes = KEY, **kw: Any) -> Side:
        """Вторая сторона в роли, обратной роли сеанса."""
        me = "acceptor" if self.role == "inviter" else "inviter"
        return Side(key, me, self.clock, **kw)   # type: ignore[arg-type]

    def view(self) -> SessionView:
        return self.engine.view(SessionView)

    # ── долгая задача ────────────────────────────────────────────────────────
    def run(self) -> "Runner":
        r = Runner(self.session, self.stop, "reserve.pair_link")
        self.runners.append(r)
        return r

    def run_guest(self) -> "Runner":
        r = Runner(self.guest, self.stop, "reserve.guest_link")
        self.runners.append(r)
        return r

    def halt(self) -> None:
        self.stop.set()
        self.net.tick()
        for r in self.runners:
            r.thread.join(WAIT_S)

    # ── открыть сессию ───────────────────────────────────────────────────────
    def connect(self, *, src: str | None = None) -> tuple[Peer, Side]:
        """Тест — вторая сторона: соединение есть (сеанс-слушатель — тест набирает с `src`, по умолчанию с адреса
        второй стороны /30; сеанс-клиент — тест принимает)."""
        if self.role == "inviter":
            return self.net.dial(self.self4, PORT, src=src or self.peer4), self.side()
        return self.net.accept_dial(), self.side()

    def open(self, st: St | None = None) -> tuple[Peer, Side, Any]:
        """Открыть обычную сессию одной линии; ответ — соединение, вторая сторона и первое `st` сеанса."""
        peer, side = self.connect()
        if self.role == "inviter":
            peer.send(side.first(words.Hello(version=VERSION, line=LINE)))
            mine = side.take(peer.line())
            peer.send(side.word(st or peer_st()))
        else:
            side.take(peer.line())                    # hello сеанса
            peer.send(side.first(st or peer_st()))
            mine = side.take(peer.line())
        if not wait(lambda: self.view().up):
            raise AssertionError("сессия не открылась (строка автомата session не «up»)")
        return peer, side, mine

    def redial(self, n: int, tries: int = 4) -> bool:
        """Клиент набрал адрес `n`-й раз: подставные часы сдвигаются на самый длинный шаг переподключения, пока он
        не наберёт (пауза могла начаться уже после прошлого сдвига) — не больше `tries` шагов."""
        step = RECONNECT_S * (1 + RECONNECT_JITTER) + 5
        for _ in range(tries):
            if self.net.wait_dials(n, QUIET_S):
                return True
            self.clock.shift(seconds=step)
            self.net.tick()
        return self.net.wait_dials(n, FACT_S)

    # ── такты ────────────────────────────────────────────────────────────────
    def live_tick(self, seconds: float = 5, *, grow: bool = False) -> None:
        """Такт `reserve.liveness` через `seconds`; `grow` — счётчик приёма линка вырос (keepalive идёт)."""
        if grow and self.rx is not None:
            self.rx += 148
        self.clock.shift(seconds=seconds)
        self.net.tick()
        self.session.liveness()

    @staticmethod
    def drain(peer: Peer, side: Any, quiet: float = QUIET_S) -> list[Any]:
        """Все слова, которые сеанс прислал, пока он не замолчал на `quiet` настоящих секунд (только для «больше
        ничего не пришло»: сам факт слова ловится без ожидания)."""
        out: list[Any] = []
        while True:
            try:
                line = peer.line(quiet)
            except AssertionError:
                return out
            if not line:
                return out
            out.append(side.take(line))

    def endpoint_tick(self, seconds: float = 15) -> None:
        self.clock.shift(seconds=seconds)
        self.net.tick()
        self.session.endpoint_tick()

    def rebuild(self) -> Any:
        """Процесс перезапущен: новый движок и новые сеанс и гостевой канал над той же базой и теми же соседями."""
        self.stop.clear()
        self.runners.clear()
        self.engine = _engine(self.kernel, self.clock, self.events)
        _neighbour_machines(self)
        self.session, self.guest = build_session(self)
        self.engine.start()
        return self.session


class Runner:
    """Долгая задача в своём потоке, как её запускает ядро: `run(stop)`."""

    def __init__(self, task: Any, stop: threading.Event, name: str) -> None:
        self.task = task
        self.stop = stop
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._body, name=name, daemon=True)
        self.thread.start()

    def _body(self) -> None:
        try:
            self.task.run(self.stop)
        except BaseException as e:            # noqa: BLE001 — сбой задачи виден тесту на остановке
            self.error = e

    def halt(self) -> bool:
        self.stop.set()
        self.thread.join(WAIT_S)
        return not self.thread.is_alive()


def _engine(kernel: Kernel, clock: FakeClock, events: EventLog) -> Machines:
    return Machines(kernel, clock.clock, events, lambda: "boot-1", monotonic=clock.monotonic)   # type: ignore[arg-type]


PAIR_HEARS = ("session:opened", "session:closed", "session:unreachable", "word:need_release")


def _toy(key: str, state: str) -> MachineSpec[Any]:
    return MachineSpec(key=key, states=(state,), events=(), table=(), facts=lambda cur: {},   # type: ignore[arg-type]
                       initial=initial(key, state), data=Data)


def _neighbour_machines(rig: Rig) -> None:
    """Игрушечные `pair`, `in` и `quorum_cand`: проекции — поля стенда; события сеанса автомату `pair` — в `Rig.pair_events`."""
    def pair_view(row: Row) -> PairView:
        return rig.pair_view

    def in_view(row: Row) -> InView:
        if rig.in_view is None:                          # слово теста: проекция приёма не читается
            raise RuntimeError("DUMMY")
        return rig.in_view

    def heard(row: Row, ev: Event, facts: Any) -> bool:
        rig.pair_events.append(ev)
        return True
    pair = replace(_toy("pair", "linked"), events=PAIR_HEARS,
                   table=tuple(rule(f"P{n}", ("linked",), name, guard=heard) for n, name in enumerate(PAIR_HEARS)))
    rig.engine.register(pair, view=pair_view)
    rig.engine.register(_toy("in", "idle"), view=in_view)

    def cand_view(row: Row) -> CandView:
        if rig.cand_view is None:                        # слово теста: проекция кандидата не читается
            raise RuntimeError("DUMMY")
        return rig.cand_view
    rig.engine.register(_toy("quorum_cand", "off"), view=cand_view)


def build_session(rig: Rig) -> tuple[Any, Any]:
    from awgbot.agent.reserve.session import build    # лениво: сбой импорта тела — провал теста, а не сбор
    return build.build(engine=rig.engine, kernel=rig.kernel, store=rig.store, compat=rig.compat, keys=rig.keys,
                       pairing=rig.pairing, pair_host=rig.pair_host, host=rig.host, parts=rig.parts, own=rig.own,
                       routes=dict(rig.routes), peers=rig.peers, slots=rig.slots, zone=rig.zone, quorum=rig.quorum,
                       settings=rig.conf, events=rig.events, net=rig.net, clock=rig.clock.clock,
                       mono=rig.clock.monotonic, rnd=lambda: 0.5)


def build_guest(rig: Rig) -> Any:
    """Гостевой канал — второй ответ той же сборки."""
    return rig.guest


def _schema(kernel: Kernel) -> None:
    tables = list(fsm_store.TABLES)
    try:                                                 # свои таблицы подпакета, если тело их объявит
        tables += list(importlib.import_module("awgbot.agent.reserve.session.schema").TABLES)
    except (ImportError, AttributeError):
        pass
    with kernel.tx(immediate=True) as cur:
        for table in tables:
            for statement in table.statements:
                cur.execute(statement)


def make(tmp_path: Path, *, role: str = "inviter", settings: dict[str, object] | None = None,
         build: bool = True) -> Rig:
    kernel = kernel_db(tmp_path / "session.db")
    _schema(kernel)
    clock = FakeClock()
    events = EventLog("reserve", kernel=kernel)
    conf = DictConf(DECLARED, {**SETTINGS, **(settings or {})})
    stop = MonoStop(clock)
    net = Net(clock, stop)
    lock = threading.Lock()
    routed: list[tuple[str, Any]] = []
    routes = {k: Route(k, routed, lock) for k in ROUTED}

    rig = Rig(tmp_path=tmp_path, kernel=kernel, clock=clock, events=events, engine=_engine(kernel, clock, events),
              conf=conf, store=fake(PairStore), compat=fake(Compat), keys=fake(Keys), pairing=fake(Pairing),
              pair_host=fake(PairHost), host=fake(session_api.SessionHost), parts=fake(session_api.StParts),
              own=fake(session_api.OwnAddr), peers=fake(peers_api.Api), slots=fake(slots_api.Api), zone=fake(Zone),
              quorum=fake(Quorum), routes=routes, routed=routed, stop=stop, net=net, role=role,
              pair_view=PairView(state="linked", role=role, id="", peer=PEER, expires=None, sessions=1,  # type: ignore[arg-type]
                                 confirmed=True),
              in_view=InView(state="idle", episode="", epoch=0, since=None, kind=None, by=None, due=None,
                             relay_until=None, tg=None, keep=None, why=None))
    self4, peer4 = (INVITER4, ACCEPTOR4) if role == "inviter" else (ACCEPTOR4, INVITER4)
    store = rig.store
    store.answer("peer", PeerRow(name=PEER, host="beta.example.org", link=LINK, cidr=CIDR, pair_port=51830,  # type: ignore[arg-type]
                              peer_port=51831, role=role, bot="beta_bot", created=clock.moment()))  # type: ignore[arg-type]
    store.answer("paired", True)
    store.answer("peer_name", PEER)
    store.answer("link", LINK)
    store.answer("addrs", Addrs(self4=self4, peer4=peer4))     # type: ignore[arg-type]
    store.answer("peer4", peer4)
    store.answer("self4", self4)
    rig.compat.answer_with("release", lambda peer_line: (None if not peer_line or peer_line == LINE else
                                                         (newer(peer_line), "me" if newer(peer_line) != LINE
                                                          else "peer")))
    rig.keys.answer("channel_key", KEY)
    rig.pairing.answer("role", role)
    rig.pairing.answer("pairing_link", None)
    rig.pair_host.answer_with("state", lambda iface: PairState(conf=True, up=rig.link_up, stamp=None,
                                                               endpoint=rig.conf_ep, rekey=rig.rekey))  # type: ignore[arg-type]
    rig.pair_host.answer("endpoint_put", None)
    fds = iter(range(40, 400))
    rig.host.answer_with("guest_socket", lambda addr, port: next(fds))
    rig.parts.answer("about", about())
    rig.parts.answer("moves", moves())
    rig.parts.answer("pkg", StPkg(gen=0, fp=""))
    for op in ("jrn", "quo", "rfp", "exposed", "zone"):
        rig.parts.answer(op, None)
    rig.own.answer("own_ip", OWN)
    rig.slots.answer("list", [])
    rig.zone.answer("sides", (ZONE_SIDE,))
    rig.zone.answer_with("side_psk", lambda slot: PSK if slot == GW_SLOT else None)
    rig.zone.answer("link_rx", None)
    rig.quorum.answer("guest_word_in", None)

    def link_live(iface: str) -> LinkLive:
        if rig.rx is None:
            raise refusal()
        hs = None if rig.handshake_age is None else clock.clock.moment(clock.now() - timedelta(seconds=rig.handshake_age))
        return LinkLive(handshake=hs, rx=rig.rx, tx=0, endpoint=rig.kernel_ep)   # type: ignore[arg-type]
    rig.peers.answer_with("link_live", link_live)

    _neighbour_machines(rig)
    if build:
        rig.session, rig.guest = build_session(rig)
        rig.engine.start()
    return rig


def guest_key(slot: int = GW_SLOT) -> bytes:
    return wire_keys.guest_key(PSK)


def gw_side() -> Callable[[FakeClock], GwSide]:
    return lambda clock: GwSide(guest_key(), clock)


__all__ = ["ACCEPTOR4", "ADMIN", "CIDR", "CONF_EP", "DECLARED", "FACT_S", "GW_SLOT", "INVITE_INVITER4", "INVITER4",
           "KERNEL_EP", "KEY", "LINE", "LINK", "OTHER_KEY", "OWN", "PAIRING_KEY", "PEER", "PORT", "PROBE_S", "QUIET_S",
           "ROUTED", "Rig", "Route", "Runner", "STRANGER4", "SUSPECT_S", "VERSION", "WAIT_S", "ZONE_SIDE", "about",
           "build_guest", "build_session", "guest_key", "make", "moves", "newer", "pair_hello", "peer_st", "refusal",
           "wait"]
