"""Тест-строки `quorum_lead`: принятая эпоха, её возврат словом второй стороны, слово следования."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast, get_args

import pytest

from awgbot.agent.quorum.model import LeaderStep
from awgbot.agent.reserve.fsm.table import Event, PairSay, Row
from awgbot.agent.reserve.fsm.views import Fenced
from awgbot.agent.reserve.quorum.model import EPOCH_SPAN, Adopted, LeadData, ProbeEpoch, QuoStep, TieMark
from awgbot.agent.wire.pair.st import St
from awgbot.agent.wire.quorum.words import QState
from tests5.reserve.qlead._rows import (F_START, F_TOLD, FJRN, FOLLOW, NOW, W_START, at, fire, got, lead,
                                        lt, off, pick, qt, row, said, snap, which)

WP = "word:quorum_pair"
ADOPTED = Adopted(e=7, at=at(-60), who="b")
FOLLOWING = lead(adopted=ADOPTED, adopt_told=7, qstate_at=at(-5))
PEER = cast(St, SimpleNamespace(name="beta", inn="serving"))


def probe(e: int, who: str = "a1") -> Event:
    return Event("word:quorum_probe", ProbeEpoch(e=e, who=who))


def word(e: int, holder: str, side: str = "a") -> Event:
    return Event(WP, QState(l=cast(Any, side), e=e, holder=cast(Any, holder), r="holder"))


# ── принятие ─────────────────────────────────────────────────────────────────
def test_t37a_probe_with_newer_epoch_is_adopted() -> None:
    r = row("fenced", lead(fenced=F_TOLD, granted=3, qstate_at=at(-5)))
    assert which(r, probe(7), snap(jrn=FJRN)) == "T37a"
    nxt = fire(r, probe(7), snap(jrn=FJRN))
    d = got(nxt)
    assert d.adopted == Adopted(e=7, at=NOW, who="a1", kept=F_TOLD)
    assert (d.granted, d.qstate_at, d.fenced) == (0, None, None)
    assert (nxt.row.state, nxt.role, nxt.role_why, nxt.row.due) == ("leading", "following", "adopt", None)
    assert not nxt.emits and not nxt.effects


def test_t37b_word_of_holder_is_adopted() -> None:
    r = row("leading", lead(granted=3, qstate_at=at(-5)))
    assert which(r, word(7, "self"), snap()) == "T37b"
    nxt = fire(r, word(7, "self"), snap())
    d = got(nxt)
    assert d.adopted == Adopted(e=7, at=NOW, who="b") and (d.granted, d.qstate_at) == (0, None)
    assert (nxt.row.state, nxt.role, nxt.role_why) == ("leading", "following", "adopt")


@pytest.mark.parametrize(("ev", "kw"), [
    (probe(5 + EPOCH_SPAN + 1), {}), (probe(5), {}), (probe(4), {}), (probe(7), {"out": "handing"}),
    (probe(7), {"out": "preparing"}), (probe(7), {"q2": True}), (probe(7), {"guest": True}),
    (word(5 + EPOCH_SPAN + 1, "self"), {}), (word(5, "self"), {}), (word(7, "self"), {"out": "confirming"}),
    (word(7, "self", "b"), {}), (word(7, "self"), {"guest": True}),
])
def test_t39_refusals(ev: Event, kw: dict[str, Any]) -> None:
    assert which(row(), ev, snap(**kw)) == ""


def test_t37a_edge_of_span_and_guest_with_moved_tail() -> None:
    assert which(row(), probe(5 + EPOCH_SPAN), snap()) == "T37a"
    assert which(row(), probe(7), snap(guest=True, tail_moved=True)) == "T37a"
    assert which(row(), probe(7), snap(out="away")) == "T37a"


def test_t37a_repeat_probe_with_newer_epoch_adopts_anew() -> None:
    r = row("leading", FOLLOWING)
    assert which(r, probe(7), snap(jrn=FOLLOW)) == ""
    assert which(r, probe(9, "a2"), snap(jrn=FOLLOW)) == "T37a"
    d = got(fire(r, probe(9, "a2"), snap(jrn=FOLLOW)))
    assert d.adopted == Adopted(e=9, at=NOW, who="a2") and d.adopt_told == 7


def test_t37c_guest_yields_from_off() -> None:
    r = row("off", LeadData())
    f = snap(guest=True, tail_moved=True, paired=False)
    assert which(r, probe(7), f) == "T37c"
    nxt = fire(r, probe(7), f)
    assert (nxt.row.state, nxt.role, nxt.role_why) == ("off", "following", "adopt")
    assert got(nxt).adopted == Adopted(e=7, at=NOW, who="a1")
    assert which(r, word(7, "self"), f) == "T37cw"
    assert which(r, probe(7), snap(guest=True, paired=False)) == ""


# ── возврат эпохи словом ─────────────────────────────────────────────────────
def test_t31a_grant_under_leader_rule_returns_fenced() -> None:
    r = row("leading", FOLLOWING)
    assert which(r, word(8, "peer"), snap(jrn=FOLLOW)) == "T31a"
    nxt = fire(r, word(8, "peer"), snap(jrn=FOLLOW))
    d = got(nxt)
    assert (d.adopted, d.granted, d.adopt_told, d.qstate_at) == (None, 8, 0, None)
    assert d.fenced == Fenced(since=NOW, told=False, start=False, hold=False)
    assert (nxt.row.state, nxt.role, nxt.role_why, nxt.row.due) == ("fenced", "fenced", "back", None)
    assert not nxt.emits


def test_t31a_told_episode_closed_by_adoption_goes_on() -> None:
    r = row("leading", replace(FOLLOWING, adopted=replace(ADOPTED, kept=F_TOLD)), due=W_START)
    nxt = fire(r, word(8, "peer"), snap(jrn=FOLLOW))
    assert got(nxt).fenced == Fenced(since=F_TOLD.since, told=True, start=False, hold=False)
    assert (nxt.row.state, nxt.role, nxt.role_why, nxt.row.due) == ("fenced", "fenced", "back", None)


def test_t37_keeps_only_told_episode_and_through_readoption() -> None:
    untold = fire(row("fenced", lead(fenced=F_START)), probe(7), snap(jrn=FJRN))
    assert got(untold).adopted == Adopted(e=7, at=NOW, who="a1")
    kept = replace(FOLLOWING, adopted=replace(ADOPTED, kept=F_TOLD))
    again = fire(row("leading", kept), probe(9), snap(jrn=FOLLOW))
    assert got(again).adopted == Adopted(e=9, at=NOW, who="a1", kept=F_TOLD)
    plain = fire(row("leading", FOLLOWING), probe(9), snap(jrn=FOLLOW))
    assert got(plain).adopted == Adopted(e=9, at=NOW, who="a1")


def test_t37b_word_of_holder_is_adopted_from_fenced_too() -> None:
    assert which(row("fenced", lead(fenced=F_TOLD)), word(7, "self"), snap(jrn=FJRN)) == "T37b"


def test_t40_not_marked_when_peer_says_idle() -> None:
    f = snap(out="away", q2=True, jrn=FOLLOW, peer_st=PEER, peer_idle=True)
    assert which(row("leading", FOLLOWING), qt("adopted"), f) == "T41"


@pytest.mark.parametrize("kw", [{"leader": False}, {"q2": True}, {"off": (off("keys"),)}])
def test_t31b_grant_without_leader_rule_returns_write_right(kw: dict[str, Any]) -> None:
    r = row("leading", FOLLOWING)
    assert which(r, word(8, "peer"), snap(jrn=FOLLOW, **kw)) == "T31b"
    nxt = fire(r, word(8, "peer"), snap(jrn=FOLLOW, **kw))
    d = got(nxt)
    assert (d.adopted, d.granted, d.adopt_told, d.fenced) == (None, 8, 0, None)
    assert (nxt.row.state, nxt.role, nxt.role_why, nxt.emits) == ("leading", "holder", "back", ())


def test_t31b_one_voter_and_told_fence_closed_with_event() -> None:
    two = replace(FOLLOWING.active, members=("a", "b")) if FOLLOWING.active is not None else None
    r = row("leading", replace(FOLLOWING, active=two, adopted=replace(ADOPTED, kept=F_TOLD)))
    assert which(r, word(8, "peer"), snap(jrn=FOLLOW)) == "T31b"
    nxt = fire(r, word(8, "peer"), snap(jrn=FOLLOW))
    assert (nxt.row.state, nxt.role, nxt.role_why) == ("leading", "holder", "back") and got(nxt).fenced is None
    assert said(nxt) == [("evt_reserveQuorum_unfenced", "")]
    assert nxt.emits[0].fields == {"server": "alpha"}


def test_t31_word_of_holder_goes_to_adoption_not_return() -> None:
    assert which(row("leading", FOLLOWING), word(8, "self"), snap(jrn=FOLLOW)) == "T37b"


@pytest.mark.parametrize(("ev", "kw"), [
    (word(7, "peer"), {}), (word(6, "peer"), {}), (word(7 + EPOCH_SPAN + 1, "peer"), {}),
    (word(8, "peer"), {"out": "away"}), (word(8, "peer"), {"out": "handing"}), (word(8, "peer"), {"guest": True}),
    (word(8, "peer", "b"), {}), (word(8, "peer"), {"jrn": replace(FOLLOW, holder="self")}),
])
def test_t31_refusals(ev: Event, kw: dict[str, Any]) -> None:
    assert which(row("leading", FOLLOWING), ev, snap(**{"jrn": FOLLOW, **kw})) == ""


def test_t31_without_adopted_mark_no_rule() -> None:
    assert which(row(), word(8, "peer"), snap(jrn=FOLLOW)) == ""


# ── кворум права записи под принятой эпохой не возвращает ────────────────────
ROWS_UNDER_ADOPTED = [
    row("leading", FOLLOWING), row("leading", replace(FOLLOWING, adopt_told=0)),
    row("fenced", replace(FOLLOWING, fenced=F_START)), row("fenced", replace(FOLLOWING, fenced=F_TOLD)),
    row("tie", FOLLOWING),
]
EVENTS_OF_TICKS = ([lt(s, fenced=fenced, yes=3) for s in get_args(LeaderStep) for fenced in (False, True)]
                   + [qt(s) for s in get_args(QuoStep)])


@pytest.mark.parametrize("r", ROWS_UNDER_ADOPTED)
@pytest.mark.parametrize("ev", EVENTS_OF_TICKS)
@pytest.mark.parametrize("peer_idle", [False, True])
@pytest.mark.parametrize("kw", [{}, {"leader": False}, {"out": "away", "q2": True}])
def test_quorum_does_not_return_write_right_under_adopted(r: Row, ev: Event, peer_idle: bool,
                                                          kw: dict[str, Any]) -> None:
    f = snap(jrn=FOLLOW, peer_idle=peer_idle, **kw)
    t = pick(r, ev, f)
    if t is None:
        return
    nxt = t.do(r, ev, f)
    assert nxt.role != "holder", t.id
    assert nxt.role == "", t.id


def test_t32_waiting_line_once_per_adoption() -> None:
    r = row("leading", replace(FOLLOWING, adopt_told=0))
    assert which(r, lt("unfence"), snap(jrn=FOLLOW)) == "T32"
    nxt = fire(r, lt("unfence"), snap(jrn=FOLLOW))
    assert got(nxt).adopt_told == 7 and got(nxt).adopted == ADOPTED
    assert (nxt.role, nxt.emits, nxt.row.state) == ("", (), "leading")
    assert which(nxt.row, lt("unfence"), snap(jrn=FOLLOW)) == ""
    again = row("leading", replace(got(nxt), adopted=Adopted(e=9, at=NOW, who="b")))
    assert which(again, lt("unfence"), snap(jrn=replace(FOLLOW, epoch=9))) == "T32"
    assert got(fire(again, lt("unfence"), snap(jrn=replace(FOLLOW, epoch=9)))).adopt_told == 9
    assert which(r, lt("hold"), snap(jrn=FOLLOW)) == ""


# ── слово следования ─────────────────────────────────────────────────────────
def test_t34_follower_word_first_and_repeats() -> None:
    r = row("leading", replace(FOLLOWING, qstate_at=None))
    assert which(r, qt("qstate"), snap(jrn=FOLLOW)) == "T34"
    nxt = fire(r, qt("qstate"), snap(jrn=FOLLOW))
    assert nxt.effects == (PairSay(QState(l="a", e=7, holder="peer", r="follower")),)
    assert got(nxt).qstate_at == NOW and nxt.role == ""
    assert which(row("leading", replace(FOLLOWING, qstate_at=at(-29))), qt("qstate"), snap(jrn=FOLLOW)) == ""
    assert which(row("leading", replace(FOLLOWING, qstate_at=at(-30))), qt("qstate"), snap(jrn=FOLLOW)) == "T34"


def test_t34_guards() -> None:
    r = row("leading", replace(FOLLOWING, qstate_at=None))
    assert which(r, qt("qstate"), snap(jrn=FOLLOW, peer_alive=False)) == ""
    assert which(row(), qt("qstate"), snap()) == ""
    assert which(r, qt("qmem"), snap(jrn=FOLLOW)) == ""


# ── отъезд по принятой эпохе и снятие отметки соседями ───────────────────────
def test_t40_t41_marks_only() -> None:
    r = row("leading", FOLLOWING)
    away: dict[str, Any] = {"jrn": FOLLOW, "out": "away", "q2": True}
    assert which(r, qt("adopted"), snap(**away, peer_idle=True)) == "T41"
    idle = fire(r, qt("adopted"), snap(**away, peer_idle=True))
    assert got(idle).adopted == replace(ADOPTED, idle_seen=True) and idle.role == ""
    assert which(idle.row, qt("adopted"), snap(**away, peer_idle=True)) == ""
    assert which(r, qt("adopted"), snap(**away, peer_st=PEER)) == "T40"
    hosting = fire(r, qt("adopted"), snap(**away, peer_st=PEER))
    assert got(hosting).adopted == replace(ADOPTED, hosting_seen=True) and hosting.role == ""
    assert which(hosting.row, qt("adopted"), snap(**away, peer_idle=True)) == ""
    assert which(r, qt("adopted"), snap(jrn=FOLLOW, peer_idle=True)) == ""    # пользователи дома
    assert which(r, qt("adopted"), snap(**away, peer_idle=True, peer_alive=False)) == ""
    assert which(r, qt("adopted"), snap(**away)) == ""                         # её `st` ещё нет


@pytest.mark.parametrize(("kind", "rule"), [("back:stuck_home", "T42"), ("out:leaving", "T44"),
                                            ("guest:takeover_rearm", "T45")])
def test_neighbours_clear_adopted_mark(kind: str, rule: str) -> None:
    r = row("leading", FOLLOWING)
    assert which(r, Event(kind), snap(jrn=FOLLOW)) == rule
    nxt = fire(r, Event(kind), snap(jrn=FOLLOW))
    d = got(nxt)
    assert (d.adopted, d.adopt_told, d.qstate_at, nxt.role, nxt.row.state) == (None, 0, None, "", "leading")
    assert which(row(), Event(kind), snap()) == ""


def test_out_home_does_not_return_epoch() -> None:
    assert which(row("leading", FOLLOWING), Event("out:home"), snap(jrn=FOLLOW)) == ""


def test_t44j_journal_passed_to_me_clears_mark() -> None:
    r = row("leading", FOLLOWING)
    assert which(r, Event("jrn:passed"), snap()) == "T44j"
    nxt = fire(r, Event("jrn:passed"), snap())
    assert got(nxt).adopted is None and nxt.role == ""
    assert which(r, Event("jrn:passed"), snap(jrn=FOLLOW)) == ""


def test_t31_return_by_word_from_tie_state() -> None:
    d = replace(FOLLOWING, tie=TieMark(since=at(-900), told=True, yes=2, v=4))
    assert which(row("tie", d), word(8, "peer"), snap(jrn=FOLLOW)) == "T31a"
    assert fire(row("tie", d), word(8, "peer"), snap(jrn=FOLLOW)).row.state == "fenced"
    free = fire(row("tie", d), word(8, "peer"), snap(jrn=FOLLOW, leader=False))
    assert (free.row.state, free.role, free.role_why) == ("tie", "holder", "back")
