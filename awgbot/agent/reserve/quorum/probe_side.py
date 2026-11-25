"""probe_side.py — сторона зондов кворума сервера: ключи зондов узлов своей линии, слово `qprobe` в обе стороны,
параметры зонда узлу, свои интерфейсы зондов.

Такт (`tick`) держит запись `rsv_probes` по предложенному составу своей линии, пиры-зонды на основном интерфейсе AWG
(`probe_peers`) и отдаёт второму серверу параметры его зонда словом `qprobe`. Её слово (`qprobe_in`) — параметры
своего зонда к её ответчику: принимаются, только когда ведут на её адрес. Какие свои интерфейсы зондов должны стоять —
`wanted`; служба хоста приводится к ним входом `apply`. Параметры зонда узла разделу документа шлюза — `probe_for`,
текстом — `probe_text`. Без пары такт убирает запись, пиры-зонды, адреса блока и пространство зондов.

Порядок записей один: «прочитал — изменил — записал» одной транзакцией с замком записи с первой строки; замок берётся,
только когда запись меняется. Чтения транзакций не открывают: их зовут из чужих. Соседи зовутся вне транзакции и вне
замка памяти.

Память процесса: ушедшая пара (поколение, параметры) слова `qprobe`, отметки сверки пиров и применения, была ли
уборка без пары. После перезапуска она пуста — слово уходит заново один раз, сверка и применение идут сразу.

Ключей и параметров зонда целиком в строках журнала нет; у исключения соседа в журнал идёт код или имя типа.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import replace
from typing import Callable, Final, Mapping, TypeVar

from awgbot.agent.kernel import wgkeys
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.peers import api as peers_api
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.quorum import probe_record
from awgbot.agent.reserve.quorum.api import QuoRefused, QuorumHost
from awgbot.agent.reserve.quorum.model import PEERS_SYNC_S, PROBE_APPLY_S
from awgbot.agent.reserve.quorum.probe_addr import ProbeAddr
from awgbot.agent.reserve.quorum.probe_model import (PROBE_OPT_KEYS, Addrs, LeadRead, OwnProbe, OwnView, ProbeNode,
                                                     ProbesState, WantedProbe, probe_iface)
from awgbot.agent.reserve.quorum.probe_peers import ProbePeers, err, main_iface
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.wire.quorum import addrs as qaddrs
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import Node, Side, other_side
from awgbot.agent.wire.quorum.words import AwgOpt, ProbeParams, QProbe, Target
from awgbot.common import srvaddr
from awgbot.core.iface.model import Opt
from awgbot.core.zone.model import Probe
from awgbot.proto.types import SHAPES, Addr4, IfName, Port

log = logging.getLogger("awgbot.agent.reserve")

OWNER: Final = "reserve"
KEY: Final = probe_record.KEY

Plan = tuple[tuple[Node, Addr4], ...]
Wanted = dict[IfName, WantedProbe]
T = TypeVar("T")


def probe_text(p: ProbeParams) -> str:
    """Конфиг зонда текстом — для раздела `quorum` документа шлюза."""
    lines = ["[Interface]", f"Address = {p.addr}/32", f"PrivateKey = {p.priv}"]
    lines += [f"{o.key} = {o.value}" for o in p.opts]
    lines += ["", "[Peer]", f"PublicKey = {p.peer_pub}"]
    if p.psk is not None:
        lines.append(f"PresharedKey = {p.psk}")
    lines += [f"AllowedIPs = {p.allowed}/32", f"Endpoint = {p.endpoint}", ""]
    return "\n".join(lines)


def _core(p: ProbeParams) -> Probe:
    return Probe(addr=p.addr, priv=p.priv, opts=tuple(Opt(key=o.key, value=o.value) for o in p.opts),
                 peer_pub=p.peer_pub, psk=p.psk, allowed=p.allowed, endpoint=p.endpoint)


def _in_block(addr: str) -> bool:
    return bool(SHAPES[Addr4](addr)) and qaddrs.is_probe(addr)


def _form_bad(p: ProbeParams) -> str:
    """Какое условие формы принятых параметров не сошлось; пусто — все сошлись."""
    if not _in_block(str(p.addr)):
        return "addr"
    if not _in_block(str(p.allowed)):
        return "allowed"
    keys = [o.key for o in p.opts]
    if any(k not in PROBE_OPT_KEYS for k in keys) or len(set(keys)) != len(keys):
        return "opts"
    host, port = srvaddr.split(p.endpoint)
    if not host or not port:
        return "endpoint"
    return ""


def _stale(rec: ProbesState | None, plan: Plan) -> bool:
    if rec is None:
        return bool(plan)
    return tuple((n.node, n.addr) for n in rec.nodes) != plan


def _find(rec: ProbesState | None, node: Node) -> ProbeNode | None:
    return next((x for x in rec.nodes if x.node == node), None) if rec is not None else None


class ProbeSide:
    def __init__(self, kernel: Kernel, state: State, session: Session, store: PairStore, host: QuorumHost,
                 peers: peers_api.Api, clock: Clock, mono: Callable[[], float], *, lead: LeadRead, addrs: Addrs,
                 view: OwnView, addr: ProbeAddr) -> None:
        self._kernel: Final = kernel
        self._state: Final = state
        self._session: Final = session
        self._store: Final = store
        self._host: Final = host
        self._peers: Final = peers
        self._clock: Final = clock
        self._mono: Final = mono
        self._lead: Final = lead
        self._addrs: Final = addrs
        self._view: Final = view
        self._addr: Final = addr
        self._hostside: Final = ProbePeers(peers, host)
        self._lock: Final = threading.Lock()
        self._apply_lock: Final = threading.Lock()       # два потока не применяют разом
        self._sent: tuple[int, ProbeParams] | None = None    # ушедший `qprobe`: поколение и параметры
        self._synced: tuple[float, int] | None = None    # прошлая сверка пиров: когда и при каком поколении
        self._applied: tuple[Wanted, float] | None = None    # прошлое применение: желаемое и когда
        self._redo = False                               # желаемого было не узнать: применить без срока
        self._cleaned = False                            # уборка без пары удалась
        self._clean_at: float | None = None
        self._clean_n = 0
        self._bad_told = False
        self._say_bad = False
        self._src_bad: Final[set[str]] = set()           # источники параметров зонда, о сбое которых уже сказано
        self._node_told: set[str] = set()

    # ── общее ────────────────────────────────────────────────────────────────
    def _side(self) -> Side | None:
        peer = self._store.peer()
        if peer is None:
            return None
        side: Side = "a" if peer.role == "inviter" else "b"
        return side

    def _bad(self, field: str) -> None:
        with self._lock:
            told, self._bad_told = self._bad_told, True
        if not told:
            log.warning("%s field=%s", "probes_bad", field)

    def _read(self, side: Side) -> ProbesState | None:
        try:
            rec = probe_record.load(self._state.get(KEY))
        except probe_record.ProbeBad as e:
            self._bad(e.field)
            return None
        if rec is not None and rec.l != side:
            self._bad("l")                               # запись прежней пары другой линии: ключи заводятся заново
            return None
        return rec

    def _change(self, side: Side, fn: Callable[[ProbesState | None], tuple[ProbesState | None, T]]) -> T:
        """Прочитать запись, изменить, записать — одной транзакцией с замком записи с первой строки. `fn` отдаёт
        (новая запись или `None` — писать нечего, ответ)."""
        with self._kernel.tx(immediate=True, owner=OWNER):
            new, out = fn(self._read(side))
            if new is not None:
                self._state.put(KEY, probe_record.dump(new))
            return out

    def _forget(self) -> None:
        with self._lock:
            self._sent = None
            self._synced = None
            self._applied = None
            self._redo = False
            self._say_bad = False
            self._src_bad.clear()
            self._node_told = set()
        self._addr.reset()

    def _once(self, told: set[str], key: str) -> bool:
        with self._lock:
            if key in told:
                return False
            told.add(key)
        return True

    def _src_failed(self, src: str, e: Exception) -> None:
        with self._lock:
            told = src in self._src_bad
            self._src_bad.add(src)
        if not told:                                     # раз на эпизод источника: параметры спрашивают каждый такт
            log.warning("%s src=%s err=%s", "probe_params", src, err(e))

    def _src_ok(self, src: str) -> None:
        with self._lock:                                 # эпизод закрывает ответ того же источника, не чужого
            self._src_bad.discard(src)

    # ── такт ─────────────────────────────────────────────────────────────────
    def tick(self) -> None:
        side = self._side()
        if side is None:
            self._tick_unpaired()
            return
        with self._lock:
            # пара была: что стояло при ней, без неё придётся убирать, даже если прежняя уборка удалась
            self._cleaned, self._clean_at = False, None
        try:
            m = self._lead.proposed()
        except Exception as e:                           # noqa: BLE001 — состава не узнать: ничего не трогается
            log.warning("%s err=%s", "probe_lead", err(e))
            return
        if m is None or m.l != side:
            return
        changed = self._nodes(side, m)
        self._peers_step(side, m.g, changed)
        self._word(side, m.g)

    def _plan(self, side: Side, m: MembersForm) -> Plan:
        out: list[tuple[Node, Addr4]] = []
        seen: set[str] = set()
        for node in m.members:
            if node in seen:
                continue
            seen.add(node)
            try:
                out.append((node, qaddrs.node_addr(side, node)))
            except ValueError:
                if self._once(self._node_told, str(node)):
                    log.warning("%s node=%s", "probes_node", node)
        return tuple(out)

    def _nodes(self, side: Side, m: MembersForm) -> bool:
        """Узлы записи — по составу; ответ — сменилась ли запись."""
        plan = self._plan(side, m)
        # такт частый: замок записи берётся, только когда запись меняется
        if not _stale(self._read(side), plan):
            return False

        def fn(rec: ProbesState | None) -> tuple[ProbesState | None, tuple[int, int] | None]:
            if not _stale(rec, plan):
                return None, None
            have = {n.node: n for n in rec.nodes} if rec is not None else {}
            nodes: list[ProbeNode] = []
            added = 0
            for node, addr in plan:
                old = have.pop(node, None)
                if old is None:
                    priv, pub = wgkeys.keypair()
                    old = ProbeNode(node=node, addr=addr, priv=priv, pub=pub, psk=wgkeys.psk(),
                                    created=self._clock.moment())
                    added += 1
                nodes.append(old if old.addr == addr else replace(old, addr=addr))
            return (ProbesState(l=side, nodes=tuple(nodes), mine=rec.mine if rec is not None else None),
                    (added, len(have)))
        done = self._change(side, fn)
        if done is None:
            return False
        log.info("%s added=%s dropped=%s", "probes_nodes", done[0], done[1])
        return True

    def _peers_step(self, side: Side, g: int, changed: bool) -> None:
        at = self._mono()
        with self._lock:
            last = self._synced
            if not (changed or last is None or last[1] != g or at - last[0] >= PEERS_SYNC_S):
                return
            self._synced = (at, g)                       # до работы: сорвавшаяся сверка повторится через срок
        rec = self._read(side)
        self._hostside.sync(side, rec.nodes if rec is not None else ())

    def _word(self, side: Side, g: int) -> None:
        p = self.probe_for(other_side(side), "h")
        if p is None:
            return
        with self._lock:
            if self._sent == (g, p):
                return
        try:
            sent = bool(self._session.say(QProbe(l=side, g=g, probe=p)))
        except Exception as e:                           # noqa: BLE001 — слово уйдёт следующим тактом
            with self._lock:
                told, self._say_bad = self._say_bad, True
            if not told:
                log.warning("%s err=%s", "qprobe_say", type(e).__name__)
            return
        if sent:
            with self._lock:
                self._sent = (g, p)
                self._say_bad = False

    def _tick_unpaired(self) -> None:
        # запасной путь: процесс упал между удалением пары и `unpaired` — запись прежней пары новой не годится
        if self._state.get(KEY) is not None:
            with self._kernel.tx(immediate=True, owner=OWNER):
                self._state.delete(KEY)
        self._forget()
        at = self._mono()
        with self._lock:
            if self._cleaned or (self._clean_at is not None and at - self._clean_at < PEERS_SYNC_S):
                return
            self._clean_at, n = at, self._clean_n
        ok = self._hostside.clean()
        with self._lock:
            if ok and n == self._clean_n:                # `unpaired` посреди прохода — уборка нужна снова
                self._cleaned = True

    def unpaired(self) -> None:
        # своей транзакции нет: удаление ложится в транзакцию события `unpair` вызывающего потока
        if self._state.get(KEY) is not None:
            self._state.delete(KEY)
        self._forget()
        with self._lock:
            self._cleaned, self._clean_at = False, None
            self._clean_n += 1

    def session_new(self) -> None:
        with self._lock:
            self._sent = None

    # ── параметры зонда узлу ─────────────────────────────────────────────────
    def probe_for(self, node: Node, target: Target, host: Addr4 | None = None) -> ProbeParams | None:
        side = self._side()
        n = _find(self._read(side), node) if side is not None else None
        if side is None or n is None:
            return None
        try:
            return self._probe(side, n, target, host)
        except Exception:                                # noqa: BLE001 — параметров не узнать: зонда пока нет
            return None

    def _probe(self, side: Side, n: ProbeNode, target: Target, host: Addr4 | None = None) -> ProbeParams | None:
        """Параметры зонда узла `n`. Исключение соседа уходит вызывающему (строка — раз на эпизод источника):
        «не узнать» — не «зонда нет». `None` — сосед ответил, а значения нет."""
        try:
            iface = main_iface(self._peers)
            if iface is None:
                return None
            params = self._peers.params(iface)
        except Exception as e:                           # noqa: BLE001
            self._src_failed("params", e)
            raise
        self._src_ok("params")
        if host is None:
            src = "own_ip" if target == "h" else "peer_ip"
            try:
                host = self._addrs.own_ip() if target == "h" else self._addrs.peer_ip()
            except Exception as e:                       # noqa: BLE001
                self._src_failed(src, e)
                raise
            self._src_ok(src)
        if params.port is None or not host:
            return None
        # по длине значения не отсеиваются: предел значения у `peers` равен пределу слова `qprobe`
        opts = tuple(AwgOpt(key=o.key, value=o.value) for o in params.opts if o.key in PROBE_OPT_KEYS and o.value)
        return ProbeParams(addr=n.addr, priv=n.priv, opts=opts, peer_pub=params.pub, psk=n.psk,
                           allowed=qaddrs.responder_addr(side, clone=(target == "r")),
                           endpoint=f"{host}:{int(params.port)}")

    # ── входящий `qprobe` ────────────────────────────────────────────────────
    def _peer_hosts(self) -> set[str]:
        """Адреса второй стороны, куда вправе вести свой зонд к её ответчику. Источник, которого не узнать, — строка
        раз на эпизод; сверка идёт по оставшимся."""
        hosts: set[str] = set()
        try:
            st = self._session.peer_st()
        except Exception as e:                           # noqa: BLE001 — остальные источники в силе
            self._src_failed("peer_st", e)
        else:
            self._src_ok("peer_st")
            if st is not None:
                hosts.add(str(st.host or ""))
        peer = self._store.peer()
        if peer is not None:
            hosts.add(str(peer.host or ""))
        try:
            hosts.add(str(self._addrs.peer_ip() or ""))
        except Exception as e:                           # noqa: BLE001 — остальные источники в силе
            self._src_failed("peer_ip", e)
        else:
            self._src_ok("peer_ip")
        hosts.discard("")
        return hosts

    def qprobe_in(self, word: QProbe) -> bool:
        side = self._side()
        if side is None or word.l == side:
            return False
        p, line, g = word.probe, word.l, word.g
        bad = _form_bad(p)
        if bad:
            log.warning("%s l=%s what=%s", "qprobe_form", line, bad)
            return True
        # зонд — только к серверу второй стороны: иначе её слово направило бы мой зонд на чужой адрес
        if srvaddr.split(p.endpoint)[0] not in self._peer_hosts():
            log.warning("%s l=%s", "qprobe_host", line)
            return True

        def same(rec: ProbesState | None) -> bool:
            return rec is not None and rec.mine is not None and (rec.mine.l, rec.mine.probe) == (line, p)

        def fn(rec: ProbesState | None) -> tuple[ProbesState | None, bool]:
            if same(rec):
                return None, False
            mine = OwnProbe(l=line, g=g, probe=p, at=self._clock.moment())
            return replace(rec if rec is not None else ProbesState(l=side), mine=mine), True
        if not same(self._read(side)) and self._change(side, fn):
            log.info("%s l=%s g=%s", "qprobe_in", line, g)
        return True

    # ── свои интерфейсы зондов ───────────────────────────────────────────────
    def wanted(self) -> Mapping[IfName, WantedProbe]:
        """Свои интерфейсы зондов, которые должны стоять. Исключение соседа — `view`, `lead.away`,
        `session.peer_st`, а в отъезде и источников параметров зонда клона (`peers.params`, `addrs.peer_ip`) — уходит
        вызывающему: желаемого не узнать — не «интерфейс не нужен». Сосед ответил, а зонда клона нет (узла нет в
        записи, порта нет, адрес второй стороны не определился) — интерфейс клона не нужен."""
        side = self._side()
        if side is None:
            return {}
        out: Wanted = {}
        rec = self._read(side)
        mine = rec.mine if rec is not None else None
        if mine is not None and mine.l == other_side(side):
            name = probe_iface(mine.l, "h")
            endpoint = self._addr.endpoint(name, mine.probe.endpoint, self._view(name) or "new")
            st = self._session.peer_st()
            quo = st.quo if st is not None else None
            port = Port(quo.port) if quo is not None and quo.l == mine.l and 1 <= quo.port <= 65535 else None
            out[name] = WantedProbe(name=name, l=mine.l, target="h",
                                    probe=_core(replace(mine.probe, endpoint=endpoint)), port=port)
        if self._lead.away():
            n = _find(rec, side)
            clone = self._probe(side, n, "r") if n is not None else None
            if clone is not None:
                name = probe_iface(side, "r")
                out[name] = WantedProbe(name=name, l=side, target="r", probe=_core(clone), port=None)
        return out

    def apply(self, force: bool = False) -> Mapping[IfName, WantedProbe]:
        with self._apply_lock:
            if self._side() is None:
                return {}
            try:
                want: Wanted = dict(self.wanted())
            except Exception as e:                       # noqa: BLE001 — желаемого не узнать: стоящее не трогается
                log.warning("%s err=%s", "probe_wanted", err(e))
                with self._lock:
                    self._redo = True
                    return dict(self._applied[0]) if self._applied is not None else {}
            at = self._mono()
            with self._lock:
                last = self._applied
                if (not force and not self._redo and last is not None and last[0] == want
                        and at - last[1] < PROBE_APPLY_S):
                    return want
                self._applied, self._redo = (want, at), False    # до работы: сорвавшееся повторится через срок
            self._bring(want)
            return want

    def _bring(self, want: Wanted) -> None:
        extra: list[IfName] = []
        try:
            extra = sorted(i.name for i in self._host.quo_state().ifaces if i.name not in want)
        except Exception as e:                           # noqa: BLE001 — не узнать — не «зондов нет»: подъём идёт
            log.warning("%s err=%s", "probe_state", err(e))
        for name in extra:
            try:
                self._host.quo_down(name)
            except Exception as e:                       # noqa: BLE001
                log.warning("%s iface=%s err=%s", "probe_down", name, err(e))
        for name in sorted(want):
            w = want[name]
            try:
                how = self._host.quo_up(name, w.probe, w.port)
            except QuoRefused as e:
                log.warning("%s iface=%s code=%s", "probe_up_refused", name, e.code)
            except Exception as e:                       # noqa: BLE001 — исход не узнать; повтор — через срок
                log.warning("%s iface=%s err=%s", "probe_up_unknown", name, err(e))
            else:
                if how == "up":
                    log.info("%s iface=%s", "probe_up", name)


__all__ = ["ProbeSide", "probe_text"]
