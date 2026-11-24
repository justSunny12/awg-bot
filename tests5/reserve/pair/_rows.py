"""_rows.py — помощник тест-строк таблиц автоматов пары: правило выбирается так, как его выбирает движок (первая
строка таблицы с подходящим состоянием, событием и выполненной охраной), без сборки подпакета и без базы."""
from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Sequence

import awgbot.proto as proto
from awgbot.agent.reserve.fsm.table import Emit, Event, Host, Next, PairSay, Row, Transition
from awgbot.proto.types import Moment

NOW = Moment("2026-03-01T12:00:00+03:00")
LATER = Moment("2026-03-01T13:00:00+03:00")
ENGINE_EVENTS = ("due", "unpair", "agent_started", "host_rebooted")
CATALOG = tomllib.loads((Path(proto.__file__).parent / "events.toml").read_text("utf-8"))
Table = Sequence[Transition[object]]


def row(machine: str, state: str, data: object, *, step: str = "") -> Row:
    return Row(machine=machine, state=state, step=step, episode="", epoch=0, rev=1,  # type: ignore[arg-type]
               entered=NOW, due=None, tries=0, why="", data=data)


def pick(table: Table, r: Row, ev: Event, f: object) -> Transition[object] | None:
    for t in table:
        if t.event != ev.kind:
            continue
        if t.src and r.state not in t.src and f"{r.state}/{r.step}" not in t.src:
            continue
        if t.guard(r, ev, f):
            return t
    return None


def which(table: Table, r: Row, ev: Event, f: object) -> str:
    """Номер сработавшей строки; ни одна — пусто."""
    t = pick(table, r, ev, f)
    return t.id if t is not None else ""


def fire(table: Table, r: Row, ev: Event, f: object) -> Next:
    t = pick(table, r, ev, f)
    assert t is not None, f"ни одна строка: {r.state} {ev.kind}"
    return t.do(r, ev, f)


def acts(nxt: Next) -> list[str]:
    """Действия видом: слово — `say:<вид>`, шаг стороны хоста — `host:<объект вызова>[:шаг]`."""
    out = []
    for e in nxt.effects:
        if isinstance(e, PairSay):
            out.append("say:" + e.word.KIND)
        elif isinstance(e, Host):
            step = getattr(e.op, "step", "")
            out.append("host:" + type(e.op).__name__ + (":" + step if step else ""))
        else:
            out.append(type(e).__name__)
    return out


def emitted(nxt: Next) -> list[tuple[str, str]]:
    return [(e.kind, e.variant) for e in nxt.emits]


def in_catalog(e: Emit) -> None:
    """Событие названо каталогом: имя, вариант и поля — из его записи."""
    assert e.kind in CATALOG, e.kind
    entry = CATALOG[e.kind]
    assert e.variant in entry.get("variants", [""]), (e.kind, e.variant)
    assert set(e.fields) <= set(entry.get("fields", {})), (e.kind, sorted(e.fields))


def table_shape(table: Table, states: Sequence[str], events: Sequence[str]) -> None:
    """Общее для таблиц: номера уникальны, состояния и события — из перечней автомата и движка."""
    ids = [t.id for t in table]
    assert len(ids) == len(set(ids)), sorted(i for i in ids if ids.count(i) > 1)
    for t in table:
        assert t.event in tuple(events) + ENGINE_EVENTS, (t.id, t.event)
        for src in t.src:
            assert src.split("/")[0] in states, (t.id, src)
