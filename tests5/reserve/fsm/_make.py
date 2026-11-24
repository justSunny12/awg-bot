"""Стенд каркаса автоматов резерва: движок над временной базой с таблицами каркаса, игрушечные автоматы.

Игрушечный автомат `out` — три состояния и счётчик в данных; `back` — сосед для событий той же транзакцией. Таблицы
строятся помощником `rule`; факты — словарь стенда (`rig.facts`), его читают охраны. Часы — подставные, монотонные —
число стенда (`rig.mono`), загрузка хоста — строка стенда (`rig.boot`). События каталога копит `Events` (выпуск
ложится после фиксации — откат его не оставляет).
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Sequence

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.fsm import codec, store
from awgbot.agent.reserve.fsm.machines import Machines
from awgbot.agent.reserve.fsm.table import Due, Effect, Emit, Event, MachineSpec, Next, Row, Send, Transition
from tests5.kit import FakeClock, kernel_db
from tests5.kit.clock import T0

codec.ROOTS = (*codec.ROOTS, "tests5.")                  # данные игрушечных автоматов — датаклассы стенда


@dataclass(frozen=True)
class Data:
    n: int = 0
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Ping:
    """Игрушечное действие."""
    what: str


@dataclass(frozen=True)
class OutView:
    state: str
    n: int


Facts = dict[str, Any]


class Events:
    def __init__(self, kernel: Kernel) -> None:
        self._kernel = kernel
        self.emitted: list[tuple[str, str, dict[str, object]]] = []

    def emit(self, kind: str, variant: str = "", fields: Any = None, **_kw: Any) -> tuple[int, ...]:
        item = (kind, variant, dict(fields or {}))
        self._kernel.after_commit(lambda: self.emitted.append(item))
        return (len(self.emitted) + 1,)

    def withdraw(self, thread: str, to: Any = None) -> int:
        return 0

    def signal(self, name: str, fields: Any = None) -> None:
        return None


def initial(machine: str, state: str) -> Callable[[], Row]:
    return lambda: Row(machine=machine, state=state, step="", episode="", epoch=0, rev=0,   # type: ignore[arg-type]
                       entered=T0.isoformat(timespec="seconds"), due=None, tries=0, why="", data=Data())  # type: ignore[arg-type]


def rule(id: str, src: Sequence[str], event: str, to: str | None = None, *, step: str | None = None,
         guard: Callable[[Row, Event, Facts], bool] | None = None, effects: Sequence[Effect] = (),
         emits: Sequence[Emit] = (), sends: Sequence[Send] = (), role: str = "", due: Callable[[Facts], Due | None] | None = None,
         bump: bool = True, fail: BaseException | None = None, episode: str | None = None) -> Transition[Facts]:
    """Строка таблицы: перейти в `to` (нет — остаться), прибавить счётчик данных, поставить действия и события."""
    def do(row: Row, ev: Event, facts: Facts) -> Next:
        if fail is not None:
            raise fail
        data = row.data
        assert isinstance(data, Data)
        new = replace(row, state=to if to is not None else row.state, step=row.step if step is None else step,
                      data=replace(data, n=data.n + 1) if bump else data,
                      episode=row.episode if episode is None else episode,
                      due=due(facts) if due is not None else row.due)
        return Next(row=new, effects=tuple(effects), emits=tuple(emits), sends=tuple(sends), role=role)   # type: ignore[arg-type]
    return Transition(id=id, src=tuple(src), event=event, guard=guard or (lambda r, e, f: True), do=do)


@dataclass
class Rig:
    kernel: Kernel
    clock: FakeClock
    events: Events
    engine: Machines
    facts: Facts = field(default_factory=dict)
    mono: list[float] = field(default_factory=lambda: [1000.0])
    boot: list[str] = field(default_factory=lambda: ["boot-1"])
    kicks: list[int] = field(default_factory=list)
    wakes: list[float] = field(default_factory=list)
    roles: list[tuple[str, str]] = field(default_factory=list)

    def spec(self, key: str, states: Sequence[str], events: Sequence[str], table: Sequence[Transition[Facts]],
             first: str | None = None) -> MachineSpec[Facts]:
        return MachineSpec(key=key, states=tuple(states), events=tuple(events), table=tuple(table),   # type: ignore[arg-type]
                           facts=lambda cur: self.facts, initial=initial(key, first or states[0]), data=Data)

    def row(self, key: str) -> Row:
        return next(r for r in self.engine.rows() if r.machine == key)

    def effects(self) -> list[tuple[str, str]]:
        """(ключ, состояние) действий очереди по порядку постановки."""
        return [(str(k), str(s)) for k, s in self.kernel.conn().execute("SELECT key, state FROM rsv_effect ORDER BY n")]

    def restart(self) -> "Rig":
        """Процесс перезапущен: новый движок над той же базой (память движка пуста, часы и загрузка — те же)."""
        return _rig(self.kernel, self.clock, self.events, self)


def _rig(kernel: Kernel, clock: FakeClock, events: Events, old: Rig | None = None,
         pool: Any = None) -> Rig:
    holder: list[Rig] = []
    engine = Machines(kernel, clock.clock, events, lambda: holder[0].boot[0], monotonic=lambda: holder[0].mono[0],
                      pool=pool, kick=lambda: holder[0].kicks.append(1), wake_in=lambda s: holder[0].wakes.append(s))
    rig = Rig(kernel=kernel, clock=clock, events=events, engine=engine)
    if old is not None:
        rig.facts, rig.mono, rig.boot, rig.kicks, rig.roles = old.facts, old.mono, old.boot, old.kicks, old.roles
        rig.wakes = old.wakes
    holder.append(rig)
    return rig


def make(tmp_path: Path, pool: Any = None) -> Rig:
    kernel = kernel_db(tmp_path / "fsm.db")
    with kernel.tx(immediate=True) as cur:
        for table in store.TABLES:
            for statement in table.statements:
                cur.execute(statement)
    return _rig(kernel, FakeClock(), Events(kernel), pool=pool)


def journal_into(rig: Rig) -> Callable[[sqlite3.Cursor, str, str], None]:
    def write(cur: sqlite3.Cursor, role: str, why: str) -> None:
        cur.execute("INSERT INTO rsv_trace (at, machine, src, event, dst, rev, rule) VALUES ('', 'jrn_meta', '', "
                    "'role', ?, 0, ?)", (role, why))
        rig.roles.append((role, why))
    return write


__all__ = ["Data", "Events", "OutView", "Ping", "Rig", "journal_into", "make", "rule"]
