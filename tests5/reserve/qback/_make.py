"""_make.py — правила автомата `quorum_back` прямым вызовом: строка, снимок перехода, события и выбор строки таблицы
(`row`, `snap`, `bt`, `qt`, `which`, `fire`). Движка здесь нет: стенд стороны над настоящим движком — `_side.py`.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, cast

from awgbot.agent.quorum.model import Tally
from awgbot.agent.reserve.fsm.table import Event, Next, Row
from awgbot.agent.reserve.fsm.views import Taking
from awgbot.agent.reserve.quorum.model import QuoTick
from awgbot.agent.reserve.quorum.qback_model import QBACK_STATES, QBackData, QBackFacts, QBackTick, Took
from awgbot.agent.reserve.quorum.qback_moves import Snap
from awgbot.agent.reserve.quorum.qback_table import KEY, TABLE, TB, TQ
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.proto.types import Moment
from tests5.reserve.qcand._make import NOW, at

NODES = ("a1", "a2")
FORM = MembersForm("a", 1, ("a", "b", "a1", "a2"))
TALLY = Tally((), ("a", "a1", "a2"), ())
FACTS = QBackFacts(paired=True, side="a", out="away", back="idle", own_e=4, exists=True)


def row(data: QBackData | None = None) -> Row:
    return Row(machine=KEY, state=QBACK_STATES[0], step="", episode="", epoch=0, rev=0, entered=NOW, due=None,
               tries=0, why="", data=data if data is not None else QBackData())


def snap(now: Moment = NOW, **kw: Any) -> Snap:
    return Snap(base=replace(FACTS, **kw), now=now)


def ids(event: str | None = None) -> list[str]:
    return [t.id.rsplit(".", 1)[-1] for t in TABLE if event is None or t.event == event]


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


def got(nxt: Next) -> QBackData:
    assert isinstance(nxt.row.data, QBackData)
    return nxt.row.data


def body(step: object = None, **kw: Any) -> QBackTick:
    """Тело такта машины: шаг и счёт после него."""
    fields: dict[str, Any] = {"tally": TALLY, "no_since": NOW, "confirming": False, "decided": False}
    fields.update(kw)
    return QBackTick(step=cast(Any, step), **fields)


def bt(step: object = None, **kw: Any) -> Event:
    return Event(TB, body(step, **kw))


def qt(step: str = "refresh") -> Event:
    return Event(TQ, QuoTick(cast(Any, step)))


def taken(stage: str = "confirm", *, e: int = 4, nodes: tuple[str, ...] = NODES, ok: tuple[str, ...] = (),
          n: int = 7, **kw: Any) -> QBackData:
    """Данные строки с решением в названной стадии: обязательства — тем же узлам."""
    taking = Taking(e=e, nodes=nodes, stage=cast(Any, stage), paused=False, busy=0, ok=ok, n=n)
    fields: dict[str, Any] = {"taking": taking, "took": Took(l="a", e=e, nodes=nodes), "no_since": NOW}
    fields.update(kw)
    return QBackData(**fields)


__all__ = ["FACTS", "FORM", "NODES", "NOW", "TALLY", "at", "body", "bt", "fire", "got", "ids", "qt", "row", "snap",
           "taken", "which"]
