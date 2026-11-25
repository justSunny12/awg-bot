"""_make.py — стенд лидера кворума гостевого экземпляра: сборка `build_guest_lead` над настоящим движком автоматов и
временной базой.

Соседние автоматы базы гостя — игрушечные: `jrn_meta` (проекция `JrnView` — поле стенда `jrn`) и `guest` (проекция
`GuestInView` — поле `guest_in`; событие `word:quorum_probe` — одна строка таблицы: тело пишется в `rig.yields`, по
слову теста строка бросает (`yield_fail`) либо стоит до события теста (`gate`)). Писатель роли журнала записывает
вызовы (`rig.roles`) и ведёт проекцию журнала: `fenced` — роль `fenced`; `holder` — держатель я; `following` —
держатель вторая сторона, код `adopt` — эпоха `LeadView.adopted`; по слову теста бросает (`role_fail`). Движок стороне
отдан через обёртку: каждое `send` — в `rig.sent`, названный вид события (`send_fail`) бросает. Швы имён — поля стенда
(`named`, `me`, `peer`, `name_fail`). Часы — стоящие, монотонные — над тем же «сейчас» (`rig.shift`). Журнал, сменившийся
между двумя чтениями одного входа, — поле `jrn_then`: ближайшее чтение проекции отдаёт прежний журнал, следующие — этот.
"""
from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, cast

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.quorum.model import Timing
from awgbot.agent.reserve.fsm import store as fsm_store
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.machines import Machines
from awgbot.agent.reserve.fsm.table import Event, MachineSpec, Next, Row, Transition
from awgbot.agent.reserve.fsm.views import GuestInView, JrnView, LeadView
from awgbot.agent.reserve.guest.ctl.api import HostSide
from awgbot.agent.reserve.quorum.guest_build import build_guest_lead
from awgbot.agent.reserve.quorum.lead_table import KEY
from awgbot.agent.reserve.quorum.model import LeadData
from awgbot.agent.wire.quorum.probe import Probe, Reply
from awgbot.agent.wire.quorum.timing import TimingDigits
from tests5.kit import EventLog, FakeClock, fake, kernel_db
from tests5.reserve.fsm._make import Data, initial
from tests5.reserve.qprobe._make import codes, lines

T = Timing()
ME = "Alpha"
PEER = "Beta"
FENCED = "evt_reserveQuorum_fenced"
UNFENCED = "evt_reserveQuorum_unfenced"
TIE = "evt_reserveQuorum_tie"
LOGGER = "awgbot.agent.reserve"
TL = "tick:quorum_leader"
WB = "word:quorum_probe"
WG = "word:quorum_guest"
MEMBERS = ("a", "b", "a1", "a2")
GATE_S = 20.0                            # предел ожидания события теста: зависший тест падает, а не висит


class _Eng:
    """Движок для стороны: каждое `send` записано, названный вид события бросает."""

    def __init__(self, rig: "Rig") -> None:
        self._rig = rig

    def send(self, machine: str, event: Event, *, cur: sqlite3.Cursor | None = None) -> str:
        self._rig.sent.append((machine, event))
        if event.kind in self._rig.send_fail:
            raise RuntimeError("DUMMY")
        return cast(str, self._rig.engine.send(machine, event, cur=cur))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._rig.engine, name)


@dataclass
class Rig:
    base: Path
    kernel: Kernel
    clock: FakeClock
    events: EventLog
    ctl: Any
    jrn: JrnView
    guest_in: GuestInView
    engine: Any = None
    side: Any = None
    traffic: Any = None
    named: bool = True
    me: str = ME
    peer: str = PEER
    name_fail: bool = False
    role_fail: bool = False
    yield_fail: bool = False
    send_fail: set[str] = field(default_factory=set)
    jrn_then: JrnView | None = None
    gate: threading.Event | None = None
    inside: threading.Event = field(default_factory=threading.Event)
    roles: list[tuple[str, str]] = field(default_factory=list)
    yields: list[Any] = field(default_factory=list)
    sent: list[tuple[str, Event]] = field(default_factory=list)
    seq: int = 0

    # ── мир вокруг ───────────────────────────────────────────────────────────
    def journal(self, **kw: Any) -> None:
        """Журнал гостя сменился мимо кворума (решение о переезде, передача, уступка)."""
        self.jrn = replace(self.jrn, **kw)

    def shift(self, seconds: float) -> None:
        self.clock.shift(seconds=seconds)

    def name_of(self, said: str) -> str:
        if self.name_fail:
            raise RuntimeError("DUMMY")
        return said

    # ── чтения стенда ────────────────────────────────────────────────────────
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

    def told(self, kind: str) -> list[Any]:
        return list(self.events.of(kind))

    def kinds(self, machine: str) -> list[str]:
        """Виды событий, которые сторона слала автомату, по порядку."""
        return [e.kind for m, e in self.sent if m == machine]

    # ── шаги ─────────────────────────────────────────────────────────────────
    def word(self, l: str | None = "a", members: tuple[str, ...] = MEMBERS, timing: TimingDigits | None = None,
             port: int = 8790) -> "Rig":
        """Слово хозяина о составе линии основы."""
        self.side.members_in(l, members, timing, port)
        return self

    def see(self, *nodes: str, e: int | None = None, w: str = "see") -> list[Reply | None]:
        """Пробы узлов на ответчике; эпоха — журнала, если не названа."""
        self.seq += 1
        epoch = self.jrn.epoch if e is None else e
        return [self.side.probe_in(Probe("a", 1, n, epoch, cast(Any, w), self.seq)) for n in nodes]

    def lead(self) -> "Rig":
        """Состав пришёл, большинство «да» набрано тактом: право записи есть, машина не ограждена."""
        self.word()
        self.see("a", "a1")
        self.side.tick()
        assert self.state() in ("leading", "off") and self.jrn.role == "holder", (self.state(), self.jrn)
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
        """Процесс перезапущен: новый движок и новая сторона над той же базой; проекции стенда остаются."""
        _assemble(self)
        if start:
            self.engine.start()
        return self


def _view_of(get: Callable[[], Any], kind: type) -> Callable[..., Any]:
    def view(row: Any) -> Any:
        return get()
    view.__annotations__ = {"row": object, "return": kind}
    return view


def _jrn_read(rig: Rig) -> JrnView:
    """Проекция журнала; по слову теста (`jrn_then`) журнал сменился мимо кворума сразу после этого чтения."""
    seen = rig.jrn
    if rig.jrn_then is not None:
        rig.jrn, rig.jrn_then = rig.jrn_then, None
    return seen


def _toy(key: str, state: str, events: tuple[str, ...] = (),
         table: tuple[Transition[Any], ...] = ()) -> MachineSpec[Any]:
    return MachineSpec(key=cast(Any, key), states=(state,), events=events, table=table, facts=lambda cur: {},
                       initial=initial(key, state), data=Data)


def _guest_table(rig: Rig) -> tuple[Transition[Any], ...]:
    def seen(row: Row, ev: Event, f: Any) -> Next:
        if rig.gate is not None:
            rig.inside.set()
            assert rig.gate.wait(GATE_S), "событие теста не пришло"
        if rig.yield_fail:
            raise RuntimeError("DUMMY")
        rig.yields.append(ev.body)
        return Next(row=row)
    return (Transition("guest.Y1", (), WB, lambda row, ev, f: True, seen),)


def _writer(rig: Rig) -> Callable[[sqlite3.Cursor, str, str], None]:
    def write(cur: sqlite3.Cursor, role: str, why: str) -> None:
        if rig.role_fail:
            raise RuntimeError("DUMMY")
        rig.roles.append((role, why))
        lead = rig.engine.view(LeadView, cur=cur)
        j = rig.jrn
        if role == "fenced":
            j = replace(j, role="fenced", fence=("start",) if why == "fence_start" else ("quorum",))
        elif role == "holder":
            j = replace(j, role="holder", holder="self", fence=())
        elif role == "following":
            j = replace(j, role="following", holder="peer", fence=(),
                        epoch=lead.adopted if why == "adopt" else j.epoch)
        rig.jrn = j
    return write


def _assemble(rig: Rig) -> None:
    rig.engine = Machines(rig.kernel, rig.clock.clock, rig.events, lambda: "boot-1", monotonic=rig.clock.monotonic)
    rig.engine.register(_toy("jrn_meta", "holder"), view=_view_of(lambda: _jrn_read(rig), JrnView))
    rig.engine.register(_toy("guest", "in", (WB,), _guest_table(rig)), view=_view_of(lambda: rig.guest_in, GuestInView))
    rig.engine.journal(_writer(rig))
    name = (lambda: rig.name_of(rig.me)) if rig.named else None
    peer_name = (lambda: rig.name_of(rig.peer)) if rig.named else None
    rig.side = build_guest_lead(cast(Engine, _Eng(rig)), rig.ctl, rig.clock.clock, rig.clock.monotonic, name=name,
                                peer_name=peer_name, traffic=rig.traffic)


def make(tmp_path: Path, *, epoch: int = 1, holder: str = "self", role: str = "holder", hook_foreign: bool = False,
         open_tail: bool = False, start: bool = True) -> Rig:
    """Гостевой экземпляр линии `a` у второго сервера; состава от хозяина ещё нет."""
    kernel = kernel_db(tmp_path / "qguest.db")
    with kernel.tx(immediate=True) as cur:
        for table in fsm_store.TABLES:
            for statement in table.statements:
                cur.execute(statement)
    jrn = JrnView(role=cast(Any, role), epoch=epoch, holder=cast(Any, holder), fence=(), applied=0, acked=0,
                  capture=True)
    guest_in = GuestInView(yielded=False, hook_foreign=hook_foreign, own_fence=False, take_tg=False,
                           open_tail=open_tail)
    rig = Rig(base=tmp_path, kernel=kernel, clock=FakeClock(), events=EventLog("reserve", kernel=kernel),
              ctl=fake(HostSide), jrn=jrn, guest_in=guest_in)
    _assemble(rig)
    if start:
        rig.engine.start()
    return rig


__all__ = ["FENCED", "GATE_S", "KEY", "LOGGER", "ME", "MEMBERS", "PEER", "Rig", "T", "TIE", "TL", "UNFENCED", "WB", "WG", "codes",
           "lines", "make"]
