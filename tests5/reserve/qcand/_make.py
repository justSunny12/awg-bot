"""_make.py — стенд автомата `quorum_cand`: таблица кандидата над настоящим движком автоматов и временной базой.

Факты — поле стенда (`rig.x`, правка — `rig.fact`): читатель отдаёт их как есть. Часы — стоящие (`rig.shift`).
События — по каталогу в строгом режиме. Исполнителей действий у движка нет: поставленные действия остаются в очереди,
и тест читает их оттуда (`rig.effects`). Для правил прямым вызовом — строка, снимок и выбор строки таблицы (`row`,
`snap`, `which`, `fire`).
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, cast

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.quorum.model import Confirm, Take, Tally, Timing
from awgbot.agent.reserve.fsm import store as fsm_store
from awgbot.agent.reserve.fsm.machines import Machines
from awgbot.agent.reserve.fsm.table import Event, MachineSpec, Next, Row, Transition
from awgbot.agent.reserve.fsm.views import InView, Taking
from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0
from awgbot.agent.reserve.quorum import cand_table
from awgbot.agent.reserve.quorum.cand_model import CandData, CandFacts, CandTick, OpenReady, PeerQ, ShareIn, Took
from awgbot.agent.reserve.quorum.cand_moves import Snap
from awgbot.agent.reserve.quorum.cand_table import KEY, TABLE
from awgbot.agent.reserve.quorum.model import QuoTick
from awgbot.agent.reserve.take.model import CodeIn
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.proto.types import Moment
from tests5.kit import EventLog, FakeClock, kernel_db
from tests5.reserve.fsm._make import Data, initial      # его импорт разрешает кодеку датаклассы стенда

BLOCKED = "evt_reserveQuorum_take_blocked"
NODES = ("a1", "a2")
TALLY = Tally((), NODES, ())
SPLIT = Tally(("a1",), ("a2",), ("b",))                 # счёт поровну: один видит, один нет
FORM = MembersForm("a", 1, ("a", "b", "a1", "a2"))
TC = "tick:quorum_candidate"
TQ = "tick:quorum"
WP = "word:quorum_pair"


def at(seconds: float = 0) -> Moment:
    """Момент стоящих часов стенда со сдвигом вперёд."""
    clock = FakeClock()
    if seconds:
        clock.shift(seconds=seconds)
    return Moment(clock.moment())


NOW = at()


def inn(state: str = "idle", epoch: int = 0, kind: str | None = None) -> InView:
    return InView(state=cast(Any, state), episode="", epoch=epoch, since=None, kind=cast(Any, kind), by=None,
                  due=None, relay_until=None, tg=None, keep=None, why=None)


PQ = PeerQ(q_gen=3, qf="dummyqf", thr=2, own=True, box=True)
FACTS = CandFacts(paired=True, side="a", members=None, active=True, off=(), timing=Timing(), me_in=True, v=3,
                  inn=inn(), block=None, code_block=None, own="uns", blind=False, peer_alive=True, down_since=None,
                  code_box=True, exists=True, me="Alpha", peer="Beta", session_up=True, own_e=4, st_g=0, ask_s=10,
                  peer_leaving=False, peer_admin=True, same_admin=False, peer_admin_open=True, own_since=NOW,
                  gw_sees=False, pq=PQ, pkg=True, gw_live=NODES)


# ── правила прямым вызовом ───────────────────────────────────────────────────
def row(data: CandData | None = None, state: str = "quiet") -> Row:
    return Row(machine=KEY, state=state, step="", episode="", epoch=0, rev=0, entered=NOW, due=None, tries=0, why="",
               data=data if data is not None else CandData())


def snap(now: Moment = NOW, **kw: Any) -> Snap:
    return Snap(base=replace(FACTS, **kw), now=now)


def which(r: Row, ev: Event, f: Snap) -> str:
    """Номер первой подходящей строки таблицы (без имени автомата); нет такой — пусто."""
    for t in TABLE:
        if t.event == ev.kind and t.guard(r, ev, f):
            return t.id.rsplit(".", 1)[-1]
    return ""


def fire(r: Row, ev: Event, f: Snap) -> Next:
    for t in TABLE:
        if t.event == ev.kind and t.guard(r, ev, f):
            return t.do(r, ev, f)
    raise AssertionError(f"строки на {ev.kind} нет")


def got(nxt: Next) -> CandData:
    assert isinstance(nxt.row.data, CandData)
    return nxt.row.data


def ct(step: object = None, **kw: Any) -> Event:
    """Такт машины кандидата: шаг и счёт после него."""
    fields: dict[str, Any] = {"tally": TALLY, "no_since": NOW, "confirming": False, "decided": False, "tie": False}
    fields.update(kw)
    return Event(TC, CandTick(step=cast(Any, step), **fields))


def tied(since: Moment | None = NOW, **kw: Any) -> Event:
    """Сверка при сложенной ничьей: счёт поровну и момент, с которого она держится."""
    return ct(None, **{"tally": SPLIT, "tie": True, "tie_since": since, **kw})


def calm(**kw: Any) -> Event:
    """Сверка без ничьей при том же счёте."""
    return ct(None, **{"tally": SPLIT, **kw})


def qt(step: str = "refresh") -> Event:
    return Event(TQ, QuoTick(cast(Any, step)))


def taken(stage: str = "confirm", *, e: int = 4, nodes: tuple[str, ...] = NODES, ok: tuple[str, ...] = (),
          busy: int = 0, n: int = 7, **kw: Any) -> CandData:
    """Данные строки с решением в названной стадии: обязательства — тем же узлам, отметки — «сейчас»."""
    taking = Taking(e=e, nodes=nodes, stage=cast(Any, stage), paused=False, busy=busy, ok=ok, n=n)
    fields: dict[str, Any] = {"peer": FORM, "taking": taking, "took": Took(l="a", e=e, nodes=nodes), "stage_at": NOW,
                              "no_since": NOW, "own_uns": True}
    fields.update(kw)
    return CandData(**fields)


# ── стенд над движком ────────────────────────────────────────────────────────
class _Reader:
    def __init__(self, rig: "Rig") -> None:
        self._rig = rig

    def facts(self, cur: Any) -> CandFacts:
        return self._rig.x


@dataclass
class Rig:
    base: Path
    kernel: Kernel
    clock: FakeClock
    events: EventLog
    x: CandFacts
    engine: Any = None
    opens: list[Any] = field(default_factory=list)      # тела `quorum:open`, дошедшие до автомата приёма

    def fact(self, **kw: Any) -> None:
        self.x = replace(self.x, **kw)

    def now(self) -> Moment:
        return Moment(self.clock.moment())

    def shift(self, seconds: float) -> None:
        self.clock.shift(seconds=seconds)

    # ── чтения ───────────────────────────────────────────────────────────────
    def row(self) -> Row:
        return cast(Row, self.engine.row(KEY))

    def data(self) -> CandData:
        d = self.row().data
        assert isinstance(d, CandData)
        return d

    def state(self) -> str:
        return self.row().state

    def rules(self) -> list[str]:
        """Сработавшие строки таблицы автомата по порядку (номера без имени автомата)."""
        rows = self.kernel.conn().execute("SELECT rule FROM rsv_trace WHERE machine = ? ORDER BY n", (KEY,))
        return [str(r[0]).rsplit(".", 1)[-1] for r in rows if r[0]]

    def effects(self) -> list[tuple[str, Any]]:
        """Очередь действий по порядку постановки: (состояние, тело действия, как его хранит движок)."""
        rows = self.kernel.conn().execute("SELECT state, body FROM rsv_effect ORDER BY n")
        return [(str(s), json.loads(b)) for s, b in rows]

    def said(self, word: str) -> list[dict[str, Any]]:
        """Ждущие действия-слова названного вида по порядку постановки: поля действия и слова одним словарём."""
        out: list[dict[str, Any]] = []
        for state, body in self.effects():
            fields = dict(body["f"])
            inner = fields.pop("word", None)
            if state == "wait" and isinstance(inner, dict) and str(inner["$c"]).endswith(":" + word):
                out.append({**fields, **inner["f"]})
        return out

    def told(self, kind: str) -> list[Any]:
        return list(self.events.of(kind))

    # ── шаги ─────────────────────────────────────────────────────────────────
    def send(self, kind: str, body: object = None) -> str:
        """Событие автомату; ответ — номер сработавшей строки (без имени автомата), пусто — «не мой переход»."""
        return str(self.engine.send(KEY, Event(kind, body))).rsplit(".", 1)[-1]

    def tick(self, step: object = None, **kw: Any) -> str:
        fields: dict[str, Any] = {"tally": TALLY, "no_since": self.now(), "confirming": False, "decided": False,
                                  "tie": False}
        fields.update(kw)
        return self.send(TC, CandTick(step=cast(Any, step), **fields))

    def tied(self, since: Moment | None = NOW, **kw: Any) -> str:
        """Сверка при сложенной ничьей: счёт поровну и момент, с которого она держится."""
        return self.tick(None, **{"tally": SPLIT, "tie": True, "tie_since": since, **kw})

    def calm(self, **kw: Any) -> str:
        """Сверка без ничьей при том же счёте."""
        return self.tick(None, **{"tally": SPLIT, **kw})

    def refresh(self) -> str:
        return self.send(TQ, QuoTick("refresh"))

    def decided(self) -> "Rig":
        """Решение записано: стадия подтверждения."""
        assert self.tick(Confirm(NODES, n=7)) == "T06"
        return self

    def to_points(self) -> "Rig":
        """Подтверждений хватило, лидер не на связи: стадия точек."""
        self.decided()
        self.fact(peer_alive=False)
        assert self.tick(Take(NODES), decided=True) == "T06t"
        return self

    def share(self, slot: int, x: int | None = None, **kw: Any) -> str:
        """Точка шлюза основы: номер — по слоту, поколение и отпечаток — ключа её линии у этого сервера."""
        q = self.x.pq
        fields: dict[str, Any] = {"slot": slot, "x": slot + GATEWAY_X0 if x is None else x,
                                  "q_gen": q.q_gen if q is not None else 0, "qf": q.qf if q is not None else ""}
        fields.update(kw)
        return self.send("gw:qshare", ShareIn(**fields))

    def ready(self, oid: str = "ab12") -> str:
        return self.send("take:input", OpenReady(oid=oid))

    def code_in(self) -> str:
        return self.send("button:code_in", CodeIn(oid="ab12", at=self.now()))

    def link(self) -> str:
        return self.send(TQ, QuoTick("code_link_watch"))

    def restart(self) -> "Rig":
        """Процесс перезапущен: новый движок над той же базой."""
        _engine(self)
        return self


def _in_spec(rig: Rig) -> MachineSpec[object]:
    """Игрушечный автомат приёма: принимает событие запуска и копит его тело."""

    def launch(row: Row, ev: Event, f: object) -> Next:
        rig.opens.append(ev.body)
        assert isinstance(row.data, Data)
        return Next(row=replace(row, data=replace(row.data, n=row.data.n + 1)))

    def facts(cur: sqlite3.Cursor) -> object:
        return {}

    return MachineSpec(key="in", states=("idle",), events=("quorum:open",),
                       table=(Transition("in.X1", (), "quorum:open", lambda row, ev, f: True, launch),),
                       facts=facts, initial=initial("in", "idle"), data=Data)


def _engine(rig: Rig) -> None:
    rig.engine = Machines(rig.kernel, rig.clock.clock, rig.events, lambda: "boot-1", monotonic=rig.clock.monotonic)
    rig.engine.register(cand_table.spec(_Reader(rig), rig.clock.clock), view=cand_table.view)
    rig.engine.register(_in_spec(rig))
    rig.engine.start()


def asking(rig: Rig) -> Rig:
    """Подтверждений хватило, лидер на связи: просьба ему ушла, стадия просьбы."""
    rig.decided()
    assert rig.tick(Take(NODES), confirming=False, decided=True) == "T06t"
    return rig


def make(tmp_path: Path) -> Rig:
    """Сервер пары на линии `b`: линия второй стороны — `a`, её состава ещё нет."""
    kernel = kernel_db(tmp_path / "qcand.db")
    with kernel.tx(immediate=True) as cur:
        for table in fsm_store.TABLES:
            for statement in table.statements:
                cur.execute(statement)
    rig = Rig(base=tmp_path, kernel=kernel, clock=FakeClock(), events=EventLog("reserve", kernel=kernel), x=FACTS)
    _engine(rig)
    return rig


__all__ = ["BLOCKED", "FACTS", "FORM", "NODES", "NOW", "PQ", "Rig", "SPLIT", "TALLY", "TC", "TQ", "WP", "asking", "at", "calm",
           "ct", "fire", "got", "inn", "make", "qt", "row", "snap", "taken", "tied", "which"]
