"""_reader.py — стенд читателя фактов `quorum_cand`: настоящий `CandReader` над настоящим движком автоматов.

Автомат кандидата зарегистрирован с настоящим читателем; проекции соседей (`InView`, `SessionView`,
`PeerAdminView`) отдают игрушечные автоматы из полей стенда. Строка пары, сессия и приём — `fake(Протокол)`; швы
`cand_needs` — подставные с записью вызовов (`rig.calls`), ответы — поля стенда. Начальные данные строки автомата —
словом теста (`make(data=…)`): так в строке лежит и состав, какого таблица не приняла бы. Сервер стенда — принявший
(линия `b`): линия второй стороны — `a`.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping, cast

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.quorum import model as qm
from awgbot.agent.quorum.model import Timing
from awgbot.agent.reserve.fsm import store as fsm_store
from awgbot.agent.reserve.fsm.machines import Machines
from awgbot.agent.reserve.fsm.table import Event, MachineSpec, Row
from awgbot.agent.reserve.fsm.views import InView, PeerAdminView, SessionView
from awgbot.agent.reserve.model import ASK_S
from awgbot.agent.reserve.package.model import PkgIn
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.pair.store.model import Peer
from awgbot.agent.reserve.quorum import cand_table
from awgbot.agent.reserve.quorum.cand_blind import OwnLook
from awgbot.agent.reserve.quorum.cand_facts import CandCore, CandReader
from awgbot.agent.reserve.quorum.cand_model import CandData, CandFacts, PeerQ
from awgbot.agent.reserve.quorum.cand_table import KEY
from awgbot.agent.reserve.quorum.lead_facts import own_timing
from awgbot.agent.reserve.quorum.model import QuoTick
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.reserve.take.api import Take
from awgbot.agent.wire.pair.st import St, StPkg, StQuo
from tests5.kit import DictConf, EventLog, FakeClock, fake, kernel_db
from tests5.reserve.fsm._make import Data, initial
from tests5.reserve.pair_keys._make import LINK
from tests5.reserve.qcand._facts import ACCEPTER, KeysRig
from tests5.reserve.qcand._make import FORM, NOW, TQ, inn

SES = SessionView(up=True, since=NOW, down_since=None, peer_st=None, peer_st_at=None, peer_version="", line_peer="")
ADM = PeerAdminView(named=False, same=False, clash=False)
LOOK = OwnLook("uns", NOW, 4, False)
STORE_NAME = "Beta"


def st(quo: StQuo | None = None, **kw: Any) -> St:
    """Слово `st` второй стороны; имя в нём — не то, что в строке пары."""
    word = St(ready=True, name="Beta-said", version="5.0.0", gen=1, ports=(51820,), host="198.51.100.7",
              you="203.0.113.5", admin=(), admin_opened=False, gw=True, tg_path=False, out="home", inn="idle", ep="",
              pkg=StPkg(gen=1, fp="dummyfp"), healthy=True, can_return=False, online=0, mem_free=0, quo=quo)
    return replace(word, **kw)


class _Eye:
    def __init__(self, rig: "Rig") -> None:
        self._rig = rig

    def look(self, side: Any, *, hosting: bool, up_s: int) -> OwnLook:
        self._rig.calls.append(("look", side, hosting, up_s))
        return self._rig.look


class _Mem:
    def __init__(self, rig: "Rig") -> None:
        self._rig = rig

    def exists(self) -> bool:
        self._rig.calls.append(("exists",))
        return self._rig.exists

    def gw_sees(self) -> bool:
        self._rig.calls.append(("gw_sees",))
        return self._rig.sees

    def gw_live(self) -> tuple[str, ...]:
        self._rig.calls.append(("gw_live",))
        return self._rig.live


class _Keys:
    def __init__(self, rig: "Rig") -> None:
        self._rig = rig

    def info(self, pkg: PkgIn | None) -> PeerQ | None:
        self._rig.calls.append(("info", pkg))
        return self._rig.pq

    def code_box(self, pkg: PkgIn | None) -> bool:
        self._rig.calls.append(("code_box", pkg))
        return self._rig.code_box


@dataclass
class Rig:
    kernel: Kernel
    clock: FakeClock
    events: EventLog
    store: Any
    session: Any
    take: Any
    conf: DictConf
    first: CandData
    keys_side: Any = None                                # настоящая сторона ключей вместо подставного шва
    calls: list[tuple[Any, ...]] = field(default_factory=list)
    inn: InView = field(default_factory=inn)
    ses: SessionView = SES
    adm: PeerAdminView = ADM
    me: str = "Alpha"
    look: OwnLook = LOOK
    exists: bool = True
    sees: bool = False
    live: tuple[str, ...] = ()
    box: PkgIn | None = None
    pq: PeerQ | None = None
    code_box: bool = False
    admin_open: bool = False
    alive: bool = True
    blocks: dict[str, Any] = field(default_factory=dict)
    engine: Any = None
    reader: Any = None

    # ── мир вокруг ───────────────────────────────────────────────────────────
    def pair(self, role: str = ACCEPTER) -> None:
        row: dict[str, Any] = dict(name=STORE_NAME, host="198.51.100.7", link=LINK, cidr="192.0.2.0/30",
                                   pair_port=51820, peer_port=51821, role=role, bot="beta_bot",
                                   created=self.clock.moment())
        self.store.reset("peer").answer("peer", Peer(**row))

    def unpair(self) -> None:
        self.store.reset("peer").answer("peer", None)

    def own(self) -> Timing:
        """Свои цифры — по настройкам стенда."""
        return own_timing(self.conf)

    def quo(self, **kw: Any) -> StQuo:
        """Её слово о кворуме: цифры и порт — как свои, пока тест не сказал иного."""
        own = self.own()
        return replace(StQuo(l="a", g=1, members=FORM.members, active=True, why=(), port=own.port, tm=own.digits()),
                       **kw)

    def said(self, quo: StQuo | None = None, **kw: Any) -> None:
        self.ses = replace(self.ses, peer_st=st(quo, **kw), peer_st_at=NOW)

    # ── швы ──────────────────────────────────────────────────────────────────
    def _name(self) -> str:
        self.calls.append(("name",))
        return self.me

    def _pkg(self) -> PkgIn | None:
        self.calls.append(("pkg",))
        return self.box

    def _admin_open(self) -> bool:
        self.calls.append(("admin_open",))
        return self.admin_open

    def _block(self, kind: str = "dead") -> Any:
        return self.blocks.get(kind)

    def services(self) -> dict[str, int]:
        """Сколько раз позваны соседи-службы (чтение строки пары — не в счёт: оно идёт курсором вызывающего)."""
        return {"alive": len(self.session.calls_of("alive")), "block": len(self.take.calls_of("block")),
                "peer_name": len(self.store.calls_of("peer_name"))}

    def block_kinds(self) -> list[str]:
        calls: list[Mapping[str, Any]] = self.take.calls_of("block")
        return [str(c.get("kind", "dead")) for c in calls]

    # ── чтения и шаги ────────────────────────────────────────────────────────
    def facts(self) -> CandFacts:
        with self.kernel.tx(immediate=True) as cur:
            return cast(CandFacts, self.reader.facts(cur))

    def core(self) -> CandCore:
        with self.kernel.tx(immediate=True) as cur:
            return cast(CandCore, self.reader.core(cur))

    def data(self) -> CandData:
        d = self.engine.row(KEY).data
        assert isinstance(d, CandData)
        return d

    def send(self, kind: str, body: object = None) -> str:
        return str(self.engine.send(KEY, Event(kind, body))).rsplit(".", 1)[-1]

    def refresh(self) -> str:
        return self.send(TQ, QuoTick("refresh"))


def _toy(key: str, events: tuple[str, ...] = ()) -> MachineSpec[object]:
    """Игрушечный сосед: строка есть, переходов нет — нужна только его проекция."""

    def facts(cur: sqlite3.Cursor) -> object:
        return {}

    name: Any = key
    return MachineSpec(key=name, states=("idle",), events=events, table=(), facts=facts, initial=initial(key, "idle"),
                       data=Data)


def _engine(rig: Rig) -> None:
    engine = Machines(rig.kernel, rig.clock.clock, rig.events, lambda: "boot-1", monotonic=rig.clock.monotonic)
    eye: Any = _Eye(rig)
    rig.reader = CandReader(engine, rig.session, rig.store, rig.take, rig.conf, name=rig._name, eye=eye,
                            mem=_Mem(rig), pkeys=rig.keys_side if rig.keys_side is not None else _Keys(rig),
                            pkg=rig._pkg, admin_open=rig._admin_open)
    spec = cand_table.spec(rig.reader, rig.clock.clock)

    def first() -> Row:
        return replace(spec.initial(), data=rig.first)

    def in_view(row: Row) -> InView:
        return rig.inn

    def session_view(row: Row) -> SessionView:
        return rig.ses

    def admin_view(row: Row) -> PeerAdminView:
        return rig.adm

    engine.register(replace(spec, initial=first), view=cand_table.view)
    engine.register(_toy("in", ("quorum:open",)), view=in_view)
    engine.register(_toy("session"), view=session_view)
    engine.register(_toy("peer_admin"), view=admin_view)
    engine.start()
    rig.engine = engine


def make(tmp_path: Path, *, role: str = ACCEPTER, paired: bool = True, data: CandData | None = None,
         settings: Mapping[str, object] | None = None, base: KeysRig | None = None) -> Rig:
    """Сервер пары с пустой строкой автомата (либо данными `data`); `base` — стенд стороны ключей: читатель встаёт
    над его ядром, строкой пары и самой стороной."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    kernel = base.kernel if base is not None else kernel_db(tmp_path / "qfacts.db")
    with kernel.tx(immediate=True) as cur:
        for table in fsm_store.TABLES:
            for statement in table.statements:
                cur.execute(statement)
    clock = base.clock if base is not None else FakeClock()
    store, session, take = base.store if base is not None else fake(PairStore), fake(Session), fake(Take)
    rig = Rig(kernel=kernel, clock=clock, events=EventLog("reserve", kernel=kernel), store=store, session=session,
              take=take, conf=DictConf((*qm.SETTINGS, ASK_S), settings), first=data if data is not None else CandData(),
              keys_side=base.side if base is not None else None)
    session.answer_with("alive", lambda: rig.alive)
    take.answer_with("block", rig._block)
    store.answer("peer_name", STORE_NAME)
    if paired:
        rig.pair(role)
    else:
        rig.unpair()
    _engine(rig)
    return rig


__all__ = ["ADM", "LOOK", "Rig", "SES", "STORE_NAME", "make", "st"]
