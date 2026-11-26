"""_make.py — стенд стороны лидера кворума: сборка `build_lead` над настоящим движком автоматов и временной базой.

Соседние автоматы (`session`, `jrn_meta`, `out`, `back`, `in`) — игрушечные, их проекции задаёт тест (`rig.put`).
Соседи-модули — `fake(Протокол)` с ответами по умолчанию; ключ кворума, пересечения сетей и имя сервера — поля стенда.
Часы — стоящие, монотонные — над тем же «сейчас» (`rig.shift`). События — по каталогу в строгом режиме.

Писатель роли журнала записывает вызовы (`rig.roles`) и ведёт проекцию игрушечного журнала: `fenced` — роль
`fenced`; `holder` — держатель я, роль `holder`; `following` — держатель вторая сторона; код `back` — эпоха
`LeadView.granted`, код `adopt` — эпоха `LeadView.adopted`. Ядро стороне отдано через обёртку: `to_disk` запоминает,
какие строки таблицы сработали к этому мигу (`rig.disk`), и отказывает по слову теста (`rig.disk_fail`). Последнее
`st` второй стороны в проекции сессии — настоящее `St` (`PeerSt`: правила читают `inn` и `name`). Движок с игрушечными
соседями и писателем роли собирает `engine_of` — отдельно от стороны: над ним же встаёт общая сборка. По слову теста
писатель роли бросает (`rig.role_fail`: переход откатывается целиком), а событие названного вида до автомата не
доходит (`rig.send_fail`).
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, cast

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.quorum import model as qm
from awgbot.agent.quorum.model import Timing
from awgbot.agent.reserve.fsm import store as fsm_store
from awgbot.agent.reserve.fsm.machines import Machines
from awgbot.agent.reserve.fsm.table import Event, MachineSpec, Row
from awgbot.agent.reserve.fsm.views import BackView, InView, JrnView, LeadView, OutView, SessionView
from awgbot.agent.reserve.pair.keys.api import Keys
from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0, RESERVE_X, CodeBox, Gens
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.pair.store.model import Peer
from awgbot.agent.reserve.quorum.lead_build import build_lead
from awgbot.agent.reserve.quorum.lead_facts import Reader
from awgbot.agent.reserve.quorum.lead_table import KEY
from awgbot.agent.reserve.quorum.model import Holder, LeadData, LeadFacts, QKeysInfo
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Live
from awgbot.agent.updates import api as updates_api
from awgbot.agent.wire.pair import st as st_wire
from awgbot.agent.wire.pair.st import St
from awgbot.agent.wire.quorum.nodes import MAX_SLOT
from awgbot.agent.wire.quorum.probe import Probe, Reply
from awgbot.agent.wire.quorum.words import QMemOk
from tests5.kit import DictConf, EventLog, FakeClock, fake, kernel_db
from tests5.reserve.fsm._make import Data, initial

T = Timing()
ME = "Alpha"
PEER = "Beta"
M_GEN = 3
FENCED = "evt_reserveQuorum_fenced"
UNFENCED = "evt_reserveQuorum_unfenced"
TIE = "evt_reserveQuorum_tie"
LOGGER = "awgbot.agent.reserve"


_sw: Any = st_wire


def PeerSt(inn: str = "idle", name: str = PEER) -> St:
    """`st` второй стороны: слово приёма и имя названы тестом, прочие поля — покой."""
    return cast(St, _sw.St(ready=True, name=name, version="5.0.0", gen=2, ports=(51820,), host="198.51.100.7",
                           you="", admin=(), admin_opened=False, gw=True, tg_path=False, out="home", inn=inn, ep="",
                           pkg=_sw.StPkg(gen=0, fp=""), healthy=True, can_return=True, online=0, mem_free=0))


def _views() -> dict[str, Any]:
    return {
        "session": SessionView(up=True, since=None, down_since=None, peer_st=None, peer_st_at=None, peer_version="",
                               line_peer=""),
        "jrn_meta": JrnView(role="holder", epoch=1, holder="self", fence=(), applied=0, acked=0, capture=True),
        "out": OutView(state="home", step="", episode="", epoch=0, since=None, due=None, kind=None, why=None,
                       tg_checked=False),
        "back": BackView(state="idle", episode="", relay_until=None, forced=False, why=None, can_return=False,
                         hold_until=None),
        "in": InView(state="idle", episode="", epoch=0, since=None, kind=None, by=None, due=None, relay_until=None,
                     tg=None, keep=None, why=None),
    }


_TOYS = (("session", "down", SessionView), ("jrn_meta", "holder", JrnView), ("out", "home", OutView),
         ("back", "idle", BackView), ("in", "idle", InView))


class _Disk:
    """Ядро для стороны: `to_disk` запоминает сработавшие к этому мигу строки таблицы."""

    def __init__(self, rig: "Rig") -> None:
        self._rig = rig

    def to_disk(self) -> None:
        if self._rig.disk_fail:
            raise OSError("DUMMY")
        self._rig.disk.append(tuple(self._rig.rules()))
        self._rig.kernel.to_disk()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._rig.kernel, name)


@dataclass
class Rig:
    base: Path
    kernel: Kernel
    clock: FakeClock
    events: EventLog
    conf: DictConf
    keys: Any
    session: Any
    store: Any
    slots: Any
    traffic: Any
    updates: Any
    line: str = "a"
    views: dict[str, Any] = field(default_factory=_views)
    engine: Any = None
    side: Any = None
    reader: Any = None
    qk: QKeysInfo | None = None
    nets: tuple[str, ...] = ()
    me: str = ME
    ids: tuple[int, ...] = ()
    roles: list[tuple[str, str]] = field(default_factory=list)
    disk: list[tuple[str, ...]] = field(default_factory=list)
    disk_fail: bool = False
    role_fail: bool = False
    send_fail: set[str] = field(default_factory=set)
    seq: int = 0

    # ── мир вокруг ───────────────────────────────────────────────────────────
    def put(self, key: str, **kw: Any) -> None:
        """Проекция соседнего автомата."""
        self.views[key] = replace(self.views[key], **kw)

    def pair(self, role: str = "inviter") -> None:
        self.line = "a" if role == "inviter" else "b"
        peer = Peer(name=PEER, host="198.51.100.7", link="awgp0", cidr="192.0.2.0/30",   # type: ignore[arg-type]
                    pair_port=51820, peer_port=51821, role=role, bot="beta_bot",         # type: ignore[arg-type]
                    created=self.clock.moment())                                         # type: ignore[arg-type]
        self.store.reset("peer").answer("peer", peer)
        self.store.reset("peer_name").answer("peer_name", PEER)

    def unpair(self) -> None:
        self.store.reset("peer").answer("peer", None)
        self.store.reset("peer_name").answer("peer_name", "")

    def gateways(self, *ids: int, unusable: tuple[int, ...] = ()) -> None:
        """Слоты шлюзов: пригодные `ids` и непригодные `unusable`."""
        self.ids = tuple(ids)
        made = [Slot(id=n, device=100 + n, name=f"gw{n}", label="", link=f"awg{n}",    # type: ignore[arg-type]
                     preferred=False, lan_mode=False, lan_subnets=[], replacing=False,
                     usable=n not in unusable, created_at=self.clock.moment())           # type: ignore[arg-type]
                for n in (*ids, *unusable)]
        self.slots.reset("list").answer("list", made)

    def poly(self, *, ok: bool = True, t: int | None = None, m: int = M_GEN, extra: tuple[int, ...] = ()) -> None:
        """Многочлен ключа кворума под нынешние слоты: порог и держатели — как их просит правило."""
        ids = [n for n in (*self.ids, *extra) if n <= MAX_SLOT]
        other = "b" if self.line == "a" else "a"
        holders = (Holder(node=other, x=RESERVE_X, ok=ok),
                   *(Holder(node=f"{self.line}{n}", x=n + GATEWAY_X0, ok=ok) for n in ids))
        self.qk = QKeysInfo(m_gen=m, t=qm.threshold(1 + len(self.ids)) if t is None else t, q_gen=1, qf="cd" * 8,
                            holders=holders)

    def shift(self, seconds: float) -> None:
        self.clock.shift(seconds=seconds)

    # ── чтения стенда ────────────────────────────────────────────────────────
    @property
    def jrn(self) -> JrnView:
        return cast(JrnView, self.views["jrn_meta"])

    def row(self) -> Row:
        return cast(Row, self.engine.row(KEY))

    def data(self) -> LeadData:
        d = self.row().data
        assert isinstance(d, LeadData)
        return d

    def state(self) -> str:
        return self.row().state

    def rules(self) -> list[str]:
        """Сработавшие строки таблицы автомата по порядку (номера без имени автомата)."""
        rows = self.kernel.conn().execute("SELECT rule FROM rsv_trace WHERE machine = ? ORDER BY n", (KEY,))
        return [str(r[0]).rsplit(".", 1)[-1] for r in rows if r[0]]

    def facts(self) -> LeadFacts:
        with self.kernel.tx() as cur:
            return cast(LeadFacts, self.reader.facts(cur))

    def voters(self) -> tuple[str, ...]:
        active = self.data().active
        assert active is not None
        return tuple(n for n in active.members if n != self.line)

    def told(self, kind: str) -> list[Any]:
        return list(self.events.of(kind))

    # ── шаги ─────────────────────────────────────────────────────────────────
    def see(self, *nodes: str, w: str = "see", e: int | None = None, h: bool = False) -> list[Reply | None]:
        """Пробы узлов на ответчике; эпоха — журнала, если не названа."""
        self.seq += 1
        active = self.data().active
        g = active.g if active is not None else 1
        epoch = self.jrn.epoch if e is None else e
        return [self.side.probe_in(Probe(self.line, g, n, epoch, w, self.seq, h))    # type: ignore[arg-type]
                for n in nodes]

    def up(self) -> "Rig":
        """Состав предложен и подтверждён второй стороной, ключи подтверждены: кворум включён."""
        if self.ids:
            self.poly()
        self.side.tick()
        mine = self.data().mine
        assert mine is not None
        assert self.side.word_in(QMemOk(self.line, mine.g))     # type: ignore[arg-type]
        assert self.side.off() == (), self.side.off()
        return self

    def lead(self) -> "Rig":
        """Кворум включён и набран: право записи есть, машина лидера не ограждена."""
        self.up()
        self.see(*self.voters())
        self.side.tick()
        assert self.state() == "leading" and self.jrn.role == "holder" and not self.roles, (self.state(), self.roles)
        return self

    def lose(self) -> "Rig":
        """Все замолчали сразу после проб: окно «да», затем срок лишения — побудками по сроку."""
        self.shift(T.yes_window_s)
        self.side.due()
        self.shift(T.down_s)
        self.side.due()
        assert self.state() == "fenced", self.state()
        return self

    def restart(self, *, start: bool = True) -> "Rig":
        """Процесс перезапущен: новый движок и новая сторона над той же базой и теми же соседями."""
        _assemble(self)
        if start:
            self.engine.start()
        return self


def _view_of(rig: Rig, key: str, kind: type) -> Callable[..., Any]:
    def view(row: Any) -> Any:
        return rig.views[key]
    view.__annotations__ = {"row": object, "return": kind}
    return view


def _writer(rig: Rig) -> Callable[[sqlite3.Cursor, str, str], None]:
    def write(cur: sqlite3.Cursor, role: str, why: str) -> None:
        if rig.role_fail:
            raise RuntimeError("DUMMY")
        rig.roles.append((role, why))
        lead = rig.engine.view(LeadView, cur=cur)
        j = rig.jrn
        if why == "back":
            j = replace(j, holder="self", epoch=lead.granted)
        if role == "fenced":
            j = replace(j, role="fenced", fence=("start",) if why == "fence_start" else ("quorum",))
        elif role == "holder":
            j = replace(j, role="holder", holder="self", fence=())
        elif role == "following":
            j = replace(j, role="following", holder="peer", fence=(),
                        epoch=lead.adopted if why == "adopt" else j.epoch)
        rig.views["jrn_meta"] = j
    return write


def engine_of(rig: Rig, *, specs: dict[str, Any] | None = None,
              more: tuple[tuple[str, str, type], ...] = ()) -> None:
    """Новый движок стенда: игрушечные соседние автоматы и писатель роли журнала; автомат кворума называет сборка.
    `specs` — свой игрушечный автомат вместо строки по умолчанию (сосед, который принимает события), `more` — ещё
    соседи (ключ, состояние, тип проекции; проекция — в `rig.views`)."""
    rig.engine = Machines(rig.kernel, rig.clock.clock, rig.events, lambda: "boot-1", monotonic=rig.clock.monotonic)
    send = rig.engine.send

    def failing(machine: str, event: Event, *, cur: sqlite3.Cursor | None = None) -> str:
        if event.kind in rig.send_fail:
            raise RuntimeError("DUMMY")
        return cast(str, send(machine, event, cur=cur))
    rig.engine.send = failing
    for key, state, kind in (*_TOYS, *more):
        spec: MachineSpec[Any] | None = (specs or {}).get(key)
        if spec is None:
            spec = MachineSpec(key=key, states=(state,), events=(), table=(),  # type: ignore[arg-type]
                               facts=lambda cur: {}, initial=initial(key, state), data=Data)
        rig.engine.register(spec, view=_view_of(rig, key, kind))
    rig.engine.journal(_writer(rig))


def _assemble(rig: Rig) -> None:
    engine_of(rig)
    ports: dict[str, Any] = {"qkeys": lambda: rig.qk, "overlaps": lambda: rig.nets, "name": lambda: rig.me}
    rig.side = build_lead(rig.engine, cast(Kernel, _Disk(rig)), rig.keys, rig.session, rig.store, rig.slots,
                          rig.traffic, rig.updates, rig.conf, rig.clock.clock, rig.clock.monotonic, **ports)
    rig.reader = Reader(rig.engine, rig.keys, rig.session, rig.store, rig.slots, rig.updates, rig.conf, **ports)


def make(tmp_path: Path, *, role: str = "inviter", gateways: tuple[int, ...] = (1, 2), paired: bool = True,
         settings: dict[str, object] | None = None) -> Rig:
    """Сервер пары (пригласивший — линия `a`) с двумя шлюзами; кворум ещё не включён: состава нет."""
    kernel = kernel_db(tmp_path / "qlead.db")
    with kernel.tx(immediate=True) as cur:
        for table in fsm_store.TABLES:
            for statement in table.statements:
                cur.execute(statement)
    clock = FakeClock()
    rig = Rig(base=tmp_path, kernel=kernel, clock=clock, events=EventLog("reserve", kernel=kernel),
              conf=DictConf(qm.SETTINGS, settings or {}), keys=fake(Keys), session=fake(Session),
              store=fake(PairStore), slots=fake(slots_api.Api), traffic=fake(traffic_api.Api),
              updates=fake(updates_api.Api))
    rig.keys.answer("info", Gens(m=M_GEN, k=1, mf="ab" * 8, code=1))
    rig.keys.answer("code_box", CodeBox(point="ab" * 16, box="cd" * 40, gen=M_GEN, mf="ab" * 8))
    rig.session.answer("alive", True)
    rig.session.answer("st_changed", None)
    rig.traffic.answer("live", Live(online=2, flowing=True))
    rig.updates.answer("running", False)
    if paired:
        rig.pair(role)
    else:
        rig.unpair()
    rig.gateways(*gateways)
    _assemble(rig)
    rig.engine.start()
    return rig


__all__ = ["FENCED", "LOGGER", "ME", "M_GEN", "PEER", "PeerSt", "Rig", "T", "TIE", "UNFENCED", "engine_of", "make"]
