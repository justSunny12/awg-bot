"""admin_table.py — автомат `peer_admin` (администратор второго сервера): таблица переходов, начальная строка,
проекция `PeerAdminView`, сборка `MachineSpec`.

Применение описателя к роли (`identity.peer_admin_put`) делает вызывающий в транзакции перехода и кладёт исход в
тело события (`AdminSeen.put`); таблица решает, что запомнить и что сказать. Пустой ответ движка — откат всей
транзакции вызывающего (и записи роли).

Строки целевой таблицы, которые правилом не стали, и почему:
- `peer_admin.T03` — `st` без описателя (сторона прежней формы): прежней формы нет;
- `peer_admin.T07` — `st` без смены (тот же отпечаток, следование, пары нет): охраны `T04`…`T06` не проходят, вызывающий
  роль не трогает — пустой ответ, ничего не пишется;
- `peer_admin.T08` — срыв транзакции: роль, строка автомата и событие — одна фиксация, срыв не меняет ничего (следующий
  `st` повторит);
- `peer_admin.T09`, `T10`, `T10b` — «открыл бот»: отметка `identity` (`Binding.seen_by` против нынешнего адаптера);
- `peer_admin.T11b` — отказ удаления пары: удаление не начинается, событие движка `unpair` не приходит.
Удаление пары (`T11`: кнопка, такт подтверждения, `gone`) — событие движка `unpair` (`Engine.clear_pair` в
транзакции перехода `pair`); события удаления выпускает автомат `pair`. `T01`, `T02` принимают и строку `named`:
новое сопряжение поверх строки, оставшейся без пары (восстановление копии), не должно отказывать всей транзакции пары.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from typing import Callable, Final, Sequence, get_args

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Emit, Event, MachineSpec, Next, Row, Transition
from awgbot.agent.reserve.fsm.views import JrnView, PeerAdminView
from awgbot.agent.reserve.pair.model import (PEER_ADMIN_STATES, AdminSeen, PeerAdminData, PeerAdminFacts,
                                             PeerAdminTableEvent)
from awgbot.agent.reserve.pair.store.api import PairStore

KEY: Final = "peer_admin"
EVENTS: Final[tuple[str, ...]] = tuple(get_args(PeerAdminTableEvent))
ANY: Final = ("none", "named")
Guard = Callable[[Row, Event, object], bool]


@dataclass(frozen=True)
class Facts:
    base: PeerAdminFacts
    peer: str                              # имя второго сервера — в события


def _fx(f: object) -> Facts:
    assert isinstance(f, Facts)
    return f


def _data(row: Row) -> PeerAdminData:
    assert isinstance(row.data, PeerAdminData)
    return row.data


def _seen(row: Row, ev: Event) -> AdminSeen:
    assert isinstance(ev.body, AdminSeen)
    return ev.body


def _put(*puts: str) -> Guard:
    return lambda row, ev, f: isinstance(ev.body, AdminSeen) and ev.body.put in puts


def _named(row: Row, ev: Event, f: object) -> Next:
    b = _seen(row, ev)
    return Next(row=replace(row, state="named", data=PeerAdminData(print=b.print, refs=b.refs, same=b.same)))


def _unnamed(row: Row, ev: Event, f: object) -> Next:
    """Сопряжение: описатель пуст или не применился — роли нет; сказать некуда, скажет первый `st`."""
    return Next(row=replace(row, state="none", data=PeerAdminData()))


def _changes(row: Row, ev: Event, f: object) -> bool:
    b, x = ev.body, _fx(f).base
    return (isinstance(b, AdminSeen) and x.paired and x.jrn != "following" and b.print != _data(row).print)


def _applied(row: Row, ev: Event, f: object) -> bool:
    return _changes(row, ev, f) and _seen(row, ev).put == "applied"


def _clash_off(row: Row, ev: Event, f: object) -> bool:
    return _applied(row, ev, f) and bool(_data(row).clash)


def _clash(row: Row, ev: Event, f: object) -> bool:
    return (_changes(row, ev, f) and _seen(row, ev).put in ("elsewhere", "over")
            and _seen(row, ev).print != _data(row).clash)


def _person(refs: tuple[object, ...]) -> str:
    first = refs[0] if refs else None
    return str(getattr(first, "subject", "")) if first is not None else ""


def _changed(row: Row, ev: Event, f: object) -> Next:
    """Описатель применён: смена человека (основная привязка другая) — событие; второй аккаунт того же человека — тихо."""
    b, d = _seen(row, ev), _data(row)
    was = _person(d.refs)
    emits = (Emit("evt_reservePair_admin_changed", "", {"peer": _fx(f).peer}),) \
        if was and was != _person(b.refs) else ()
    new = PeerAdminData(print=b.print, refs=b.refs, same=b.same, clash="")
    return Next(row=replace(row, state="named", data=new), emits=emits)


def _clashed(row: Row, ev: Event, f: object) -> Next:
    b = _seen(row, ev)
    emits = (Emit("evt_reservePair_admin_clash", "", {"peer": _fx(f).peer}),) if b.put == "elsewhere" else ()
    return Next(row=replace(row, data=replace(_data(row), clash=b.print)), emits=emits)


def _unpair(row: Row, ev: Event, f: object) -> Next:
    return Next(row=replace(row, state="none", step="", episode="", epoch=0, due=None, tries=0, why="",
                            data=PeerAdminData()))


def _yes(row: Row, ev: Event, f: object) -> bool:
    return True


TABLE: Final[Sequence[Transition[object]]] = (
    Transition("peer_admin.T01", ANY, "word:pair_admin", _put("applied"), _named),
    Transition("peer_admin.T01c", ANY, "word:accept_commit", _put("applied"), _named),
    Transition("peer_admin.T02", ANY, "word:pair_admin", _put("empty", "elsewhere", "over"), _unnamed),
    Transition("peer_admin.T02c", ANY, "word:accept_commit", _put("empty", "elsewhere", "over"), _unnamed),
    Transition("peer_admin.T06", ANY, "word:st", _clash_off, _changed),
    Transition("peer_admin.T04", ANY, "word:st", _applied, _changed),
    Transition("peer_admin.T05", ANY, "word:st", _clash, _clashed),
    Transition("peer_admin.T11", (), "unpair", _yes, _unpair),
)


def view(row: Row) -> PeerAdminView:
    d = _data(row)
    return PeerAdminView(named=row.state == "named", same=d.same, clash=bool(d.clash))


def spec(engine: Engine, store: PairStore, clock: Clock) -> MachineSpec[object]:
    def facts(cur: sqlite3.Cursor) -> object:
        peer = store.peer(cur)
        near = frozenset(r.machine for r in engine.rows())
        jrn = engine.view(JrnView, cur=cur).role if "jrn_meta" in near else "holder"
        base = PeerAdminFacts(paired=peer is not None, jrn=jrn)
        return Facts(base=base, peer=peer.name if peer is not None else "")

    def initial() -> Row:
        return Row(machine=KEY, state="none", step="", episode="", epoch=0, rev=0, entered=clock.moment(), due=None,
                   tries=0, why="", data=PeerAdminData())

    return MachineSpec(key=KEY, states=tuple(PEER_ADMIN_STATES), events=EVENTS, table=TABLE, facts=facts,
                       initial=initial, data=PeerAdminData)


__all__ = ["EVENTS", "KEY", "TABLE", "spec", "view"]
