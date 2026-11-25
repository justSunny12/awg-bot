"""_rows.py — помощник тест-строк автомата `quorum_lead`: правило выбирается так, как его выбирает движок (первая
строка таблицы с подходящим состоянием, событием и выполненной охраной), без сборки и без базы. Снимок фактов —
фабрикой с умолчаниями: пользователи дома, пара есть, кворум включён, голосующих трое."""
from __future__ import annotations

import tomllib
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Sequence, cast

import awgbot.proto as proto
from awgbot.agent.quorum.model import Members, Off, Timing
from awgbot.agent.reserve.fsm.table import Due, Emit, Event, Next, Row, Transition
from awgbot.agent.reserve.fsm.views import Fenced, JrnView
from awgbot.agent.reserve.quorum.lead_moves import Snap
from awgbot.agent.reserve.quorum.lead_table import KEY, TABLE
from awgbot.agent.reserve.quorum.model import LeadData, LeadFacts, LeadTick, QuoTick
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.proto.types import Moment

NOW = Moment("2026-03-01T12:00:00+03:00")
ENGINE_EVENTS = ("due", "unpair", "agent_started", "host_rebooted")
CATALOG = tomllib.loads((Path(proto.__file__).parent / "events.toml").read_text("utf-8"))
Table = Sequence[Transition[object]]


def at(seconds: int) -> Moment:
    """Момент со сдвигом от `NOW`."""
    return Moment((datetime.fromisoformat(NOW) + timedelta(seconds=seconds)).isoformat(timespec="seconds"))


FORM = MembersForm("a", 1, ("a", "b", "a1", "a2"))
JRN = JrnView(role="holder", epoch=5, holder="self", fence=(), applied=10, acked=10, capture=True)
FJRN = replace(JRN, role="fenced", fence=("quorum",))
FOLLOW = replace(JRN, role="following", epoch=7, holder="peer")
W_START = Due(at=at(27), mono=27.0, boot="b1")
W_QUIET = Due(at=at(300), mono=300.0, boot="b1")
W_BACK = Due(at=at(15), mono=15.0, boot="b1")
F_START = Fenced(since=at(-30), told=False, start=True, hold=False)
F_TOLD = Fenced(since=at(-100), told=True, start=False, hold=False)


def tid(n: str) -> str:
    return f"{KEY}.{n}"


def off(code: str) -> Off:
    return Off(code=cast(Any, code), rule=None, net=None, slot=None)


def facts(**kw: Any) -> LeadFacts:
    base = LeadFacts(paired=True, side="a", members=Members(FORM), acked=True, off=(), timing=Timing(), leader=True,
                     q2=False, out="home", busy=False, fleet=False, jrn=JRN, guest=False, waiting=False,
                     hook_foreign=False, tail_moved=False, peer_st=None, peer_alive=True, peer_idle=False,
                     code_box=True, keys_confirmed=True, qkeys_fit=True)
    return replace(base, **kw)


def snap(now: Moment = NOW, **kw: Any) -> Snap:
    return Snap(base=facts(**kw), now=now, me="alpha", wait_start=W_START, wait_quiet=W_QUIET, wait_back=W_BACK)


def lead(**kw: Any) -> LeadData:
    """Данные строки лидера с подтверждённым составом."""
    return replace(LeadData(mine=FORM, active=FORM, acked_at=at(-3600), keys_ok=True), **kw)


def row(state: str = "leading", d: LeadData | None = None, *, due: Due | None = None) -> Row:
    return Row(machine=KEY, state=state, step="", episode="", epoch=0, rev=1, entered=NOW, due=due, tries=0, why="",
               data=lead() if d is None else d)


def lt(step: str = "hold", **kw: Any) -> Event:
    """Такт машины лидера; умолчание — «да» всех троих, ограждения и ничьей нет."""
    body = LeadTick(step=cast(Any, step), yes=3, v=3, tie=False, back=False, fresh=False, fenced=False,
                    starting=False, hopeful=False)
    return Event("tick:quorum_leader", replace(body, **kw))


def qt(step: str) -> Event:
    return Event("tick:quorum", QuoTick(cast(Any, step)))


def pick(r: Row, ev: Event, f: object, table: Table = TABLE) -> Transition[object] | None:
    for t in table:
        if t.event != ev.kind:
            continue
        if t.src and r.state not in t.src and f"{r.state}/{r.step}" not in t.src:
            continue
        if t.guard(r, ev, f):
            return t
    return None


def which(r: Row, ev: Event, f: object) -> str:
    """Номер сработавшей строки (без имени автомата); ни одна — пусто."""
    t = pick(r, ev, f)
    return t.id.split(".", 1)[1] if t is not None else ""


def fire(r: Row, ev: Event, f: object) -> Next:
    t = pick(r, ev, f)
    assert t is not None, f"ни одна строка: {r.state} {ev.kind}"
    return t.do(r, ev, f)


def got(nxt: Next) -> LeadData:
    assert isinstance(nxt.row.data, LeadData)
    return nxt.row.data


def said(nxt: Next) -> list[tuple[str, str]]:
    for e in nxt.emits:
        in_catalog(e)
    return [(e.kind, e.variant) for e in nxt.emits]


def in_catalog(e: Emit) -> None:
    """Событие названо каталогом: имя, вариант и поля — из его записи."""
    assert e.kind in CATALOG, e.kind
    entry = CATALOG[e.kind]
    assert e.variant in entry.get("variants", [""]), (e.kind, e.variant)
    own = entry.get("variant", {}).get(e.variant, {}).get("fields", {})  # поля, которые есть только у варианта
    assert set(e.fields) <= set(entry.get("fields", {})) | set(own), (e.kind, sorted(e.fields))


def table_shape(table: Table, states: Sequence[str], events: Sequence[str]) -> None:
    """Номера уникальны, состояния и события — из перечней автомата и движка."""
    ids = [t.id for t in table]
    assert len(ids) == len(set(ids)), sorted(i for i in ids if ids.count(i) > 1)
    for t in table:
        assert t.event in tuple(events) + ENGINE_EVENTS, (t.id, t.event)
        for src in t.src:
            assert src.split("/")[0] in states, (t.id, src)
