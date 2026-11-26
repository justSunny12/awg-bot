"""Автомат `quorum_cand`: окно аварийного кода по голосам — решение «на паузе», открытие и закрытие окна вне решения,
кому и что сказано, повторное открытие. Ввод кода и исход процесса — `test_code_in.py`, окно по линку —
`test_code_link.py`."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from awgbot.agent.quorum.model import Confirm, Rel, Tally
from awgbot.agent.reserve.fsm.views import Taking
from awgbot.agent.reserve.quorum import cand_win as w
from awgbot.agent.reserve.quorum.cand_model import CandData, CandTie, CodeWin, Took
from awgbot.agent.wire.quorum.words import QMem
from tests5.reserve.qcand._make import (FACTS, FORM, NODES, NOW, TALLY, WP, Rig, at, ct, fire, got, inn, make, qt,
                                        row, snap, taken, which)

FEW = Tally((), ("a1",), ("a2",))                       # «нет» есть, большинства нет, никто не видит
SEEN = Tally(("a1",), (), ("a2",))
OPEN = CodeWin(open=True, since=NOW, episode=NOW, by="quorum", told=True)
NEED = {"peer": "Beta", "me": "Alpha", "since": NOW, "no": 1, "voters": 3, "threshold": 2, "reason": "short"}


def qrel(*slots: int, e: int = 4) -> list[dict[str, Any]]:
    return [{"slot": s, "mine": False, "once": True, "l": "a", "e": e} for s in slots]


def needed(rig: Rig) -> list[str]:
    return [e.variant for e in rig.told(w.CODE_NEEDED)]


def shut(rig: Rig) -> list[str]:
    return [e.variant for e in rig.told(w.CODE_SHUT)]


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    r = make(tmp_path)
    r.fact(st_g=1)
    assert r.send(WP, QMem("a", 1, FORM.members)) == "T01"
    return r


def windowed(rig: Rig) -> Rig:
    """Окно открыто по голосам вне решения."""
    assert rig.tick(None, tally=FEW) == "W20"
    return rig


# ── решение «на паузе» ───────────────────────────────────────────────────────
@pytest.mark.parametrize("block", ["damper", "interval"])
def test_pause_only_opens_code_stage(rig: Rig, block: str) -> None:
    rig.fact(block=block)
    rig.shift(30)
    assert rig.tick(Confirm(NODES, n=1), no_since=at(10), confirming=True) == "T08"
    d = rig.data()
    assert d.taking == Taking(e=4, nodes=(), stage="code", paused=True, busy=0, ok=(), n=0)
    assert (d.took, d.stage_at, d.no_since, d.own_uns, d.auto_block) == (None, at(30), at(10), True, block)
    assert d.code == OPEN and rig.state() == "code" and rig.effects() == []
    assert needed(rig) == ["at_reserve", "at_primary"]
    assert rig.told(w.CODE_NEEDED)[0].fields == {**NEED, "no": 2, "peer_told": True, "same_admin": False}
    d = got(fire(row(), ct(Confirm(NODES, n=1), no_since=None), snap(now=at(3), block=block, own_since=None)))
    assert (d.no_since, d.code.since) == (at(3), at(3))             # ни начала большинства, ни своего момента


def test_pause_with_own_sees_plain_block(rig: Rig) -> None:
    rig.fact(block="damper", own="see")
    assert rig.tick(Confirm(NODES, n=1)) == "T07"
    assert rig.data().taking is None and not rig.data().code.open and rig.events.kinds() == []


@pytest.mark.parametrize("facts", [{"code_block": "not_ready"}, {"code_block": "no_data"}, {"own_e": None},
                                   {"inn": inn("opening")}, {"own": "sus"}])
def test_pause_with_code_block_plain_block(rig: Rig, facts: dict[str, Any]) -> None:
    rig.fact(block="interval", **facts)
    assert rig.tick(Confirm(NODES, n=1)) == "T07"
    assert rig.data().taking is None and rig.data().auto_block == "interval" and not rig.data().code.open


def test_pause_code_closed_is_not_block(rig: Rig) -> None:
    rig.fact(block="damper", code_block="code_closed")
    assert rig.tick(Confirm(NODES, n=1)) == "T08" and rig.data().code.open
    assert which(row(), ct(Confirm(NODES, n=1)), snap(block="busy", code_block="code_closed")) == "T07"


def test_pause_window_already_open_no_event(rig: Rig) -> None:
    windowed(rig)
    window = rig.data().code
    rig.fact(block="damper")
    rig.shift(9)
    assert rig.tick(Confirm(NODES, n=1)) == "T08"
    d = rig.data()
    assert d.code == window and d.taking is not None and d.taking.paused
    assert needed(rig) == ["at_reserve", "at_primary"]


def test_pause_repeat_confirm_no_transition(rig: Rig) -> None:
    rig.fact(block="damper")
    assert rig.tick(Confirm(NODES, n=1)) == "T08"
    before = rig.data()
    assert rig.tick(Confirm(NODES, n=2)) == ""
    rig.fact(block="interval")
    assert rig.tick(Confirm(NODES, n=3)) == ""
    rig.fact(block="manual_dns")
    assert rig.tick(Confirm(NODES, n=4)) == ""
    assert rig.data() == before and len(needed(rig)) == 2


def test_paused_resumes_on_confirm(rig: Rig) -> None:
    rig.fact(block="damper")
    assert rig.tick(Confirm(NODES, n=1), no_since=NOW) == "T08"
    window = rig.data().code
    rig.shift(40)
    rig.fact(block=None, own_e=6)                                   # эпоха за паузу поднялась
    assert rig.tick(Confirm(("a2", "a3"), n=9), no_since=at(20), confirming=True) == "T08r"
    d = rig.data()
    assert d.taking == Taking(e=6, nodes=("a2", "a3"), stage="confirm", paused=False, busy=0, ok=(), n=9)
    assert d.took == Took(l="a", e=6, nodes=("a2", "a3"))
    assert (d.stage_at, d.no_since, d.own_uns, d.auto_block) == (at(40), NOW, True, None)
    assert d.code == window and len(needed(rig)) == 2 and rig.effects() == []
    paused = replace(before_resume(), code=CodeWin(open=False, pending=True))
    assert which(row(paused), ct(Confirm(NODES, n=9)), snap()) == ""            # код введён — исход впереди
    assert which(row(before_resume()), ct(Confirm(NODES, n=9)), snap(side=None)) == ""
    assert got(fire(row(before_resume()), ct(Confirm(NODES, n=9)), snap(own="see"))).own_uns is False


def before_resume() -> CandData:
    taking = Taking(e=4, nodes=(), stage="code", paused=True, busy=0)
    return CandData(peer=FORM, taking=taking, stage_at=NOW, no_since=NOW, own_uns=True, auto_block="damper")


def test_paused_survives_settle(rig: Rig) -> None:
    rig.fact(block="damper")
    assert rig.tick(Confirm(NODES, n=1)) == "T08"
    before = rig.data()
    assert rig.tick(None, confirming=False, decided=False) == ""
    rig.restart()
    assert rig.tick(None, confirming=False, decided=False) == ""
    assert rig.data() == before and rig.state() == "code"


def test_paused_released_when_majority_gone(rig: Rig) -> None:
    rig.fact(block="damper")
    assert rig.tick(Confirm(NODES, n=1)) == "T08"
    window = rig.data().code
    assert rig.tick(None, tally=FEW, confirming=True) == "W12p"
    d = rig.data()
    assert (d.taking, d.no_since, d.stage_at, d.own_uns) == (None, None, None, False)
    assert d.code == window and window.open and rig.effects() == [] and shut(rig) == []
    assert rig.tick(None, tally=FEW) == ""                          # окно дальше ведут голоса: никто не видит
    assert which(row(before_resume()), ct(None, tally=FEW), snap(inn=inn("opening"))) == ""


def test_single_voter_releases_decision(rig: Rig) -> None:
    rig.decided()
    rig.fact(v=1)
    assert rig.tick(None, confirming=True) == "W22"
    assert rig.data().taking is None and rig.said("QRel") == qrel(1, 2)
    assert which(row(taken("ask")), ct(None, confirming=True), snap(v=0)) == "W22"
    assert which(row(taken("opened")), ct(None, confirming=True), snap(v=1)) == ""
    assert which(row(taken("ask")), ct(None, confirming=True), snap(v=2)) == ""


# ── открытие окна вне решения ────────────────────────────────────────────────
def test_window_opens_out_of_decision(rig: Rig) -> None:
    rig.shift(12)
    rig.fact(own_since=at(3))
    assert rig.tick(None, tally=FEW) == "W20"
    assert rig.data().code == CodeWin(open=True, since=at(3), episode=at(3), by="quorum", told=True, closed=None,
                                      closed_at=None, pending=False, tries=())
    assert rig.state() == "code" and rig.data().taking is None and rig.effects() == []
    mine = rig.told(w.CODE_NEEDED)[0]
    assert mine.variant == "at_reserve"
    assert mine.fields == {**NEED, "since": at(3), "peer_told": True, "same_admin": False}
    nxt = fire(row(), ct(None, tally=FEW), snap(now=at(8), own_since=None))
    assert got(nxt).code.since == at(8) and nxt.effects == () and nxt.sends == ()


def test_window_reason_alone_single_voter(rig: Rig) -> None:
    rig.fact(v=1)
    assert rig.tick(None, tally=Tally((), (), ())) == "W20"
    fields = rig.told(w.CODE_NEEDED)[0].fields
    assert [fields[k] for k in ("no", "voters", "threshold", "reason")] == [0, 1, 1, "alone"]
    assert "off" not in fields
    off = fire(row(), ct(None, tally=Tally((), (), ())), snap(v=0)).emits[0].fields
    assert [off[k] for k in ("voters", "threshold", "reason")] == [0, 0, "off"] and "off" not in off


def test_window_same_admin_single_event(rig: Rig) -> None:
    rig.fact(same_admin=True)
    windowed(rig)
    assert needed(rig) == ["at_reserve_same"] and rig.data().code.told is True
    assert rig.told(w.CODE_NEEDED)[0].fields == {**NEED, "peer_told": True}


def test_window_reaches_peer_admin_two_events(rig: Rig) -> None:
    windowed(rig)
    mine, theirs = rig.told(w.CODE_NEEDED)
    assert (mine.variant, theirs.variant) == ("at_reserve", "at_primary")
    assert mine.fields["peer_told"] is True and theirs.fields == NEED


@pytest.mark.parametrize("facts", [{"peer_admin": False}, {"peer_admin_open": False},
                                   {"peer_admin": False, "same_admin": True}])
def test_window_no_peer_admin_not_told(rig: Rig, facts: dict[str, Any]) -> None:
    rig.fact(**facts)
    windowed(rig)
    assert needed(rig) == ["at_reserve"] and rig.data().code.told is False
    assert rig.told(w.CODE_NEEDED)[0].fields == {**NEED, "peer_told": False, "same_admin": False}


@pytest.mark.parametrize("facts, tally, data", [
    ({"own": "see"}, FEW, None),
    ({"own": "sus"}, FEW, None),
    ({}, SEEN, None),
    ({}, TALLY, None),                                              # «нет» ровно на пороге большинства
    ({"inn": inn("opening")}, FEW, None),
    ({}, FEW, CandData(peer=FORM, code=CodeWin(open=False, pending=True))),
    ({"code_block": "not_ready"}, FEW, None),
    ({"code_block": "no_data"}, FEW, None),
    ({}, FEW, taken("confirm")),
    ({}, FEW, CandData(peer=FORM, tie=CandTie(since=NOW, told=True, over=NOW, y=0, v=3))),     # срок отбоя идёт
    ({}, FEW, CandData(peer=FORM, code=OPEN)),
])
def test_window_not_opened(facts: dict[str, Any], tally: Tally, data: CandData | None) -> None:
    assert which(row(data), ct(None, tally=tally, confirming=True), snap(**facts)) == ""
    assert which(row(), ct(None, tally=FEW), snap()) == "W20"
    quiet_tie = CandData(peer=FORM, tie=CandTie(since=NOW, told=False))
    assert which(row(quiet_tie), ct(None, tally=FEW), snap(code_block="code_closed", inn=inn("relaying"))) == "W20"


def test_window_opens_one_below_majority(rig: Rig) -> None:
    rig.fact(v=5)
    assert rig.tick(None, tally=Tally((), ("a1", "a2", "a3"), ())) == ""
    assert rig.tick(None, tally=Tally((), NODES, ())) == "W20"
    fields = rig.told(w.CODE_NEEDED)[0].fields
    assert [fields[k] for k in ("no", "voters", "threshold")] == [2, 5, 3]


# ── повторное открытие ───────────────────────────────────────────────────────
def test_window_reopen_same_episode(rig: Rig) -> None:
    windowed(rig)
    rig.shift(5)
    assert rig.tick(None, tally=SEEN) == "W21"
    rig.shift(5)
    assert rig.tick(None, tally=FEW) == "W20"
    assert needed(rig) == ["at_reserve", "at_primary", "at_primary"]            # своему — один раз за эпизод
    assert rig.data().code == OPEN and rig.told(w.CODE_NEEDED)[2].fields == NEED


def test_window_reopen_same_admin_repeats(rig: Rig) -> None:
    rig.fact(same_admin=True)
    windowed(rig)
    assert rig.tick(None, tally=SEEN) == "W21" and rig.tick(None, tally=FEW) == "W20"
    assert needed(rig) == ["at_reserve_same", "at_reserve_same"]


def test_window_reopen_late_peer_admin(rig: Rig) -> None:
    rig.fact(peer_admin_open=False)
    windowed(rig)
    assert rig.tick(None, tally=SEEN) == "W21" and rig.tick(None, tally=FEW) == "W20"
    assert needed(rig) == ["at_reserve"] and rig.data().code.told is False     # сказать по-прежнему некому
    assert rig.tick(None, tally=SEEN) == "W21"
    rig.fact(peer_admin_open=True)
    assert rig.tick(None, tally=FEW) == "W20"
    assert needed(rig) == ["at_reserve", "at_primary"] and rig.data().code.told is True
    assert shut(rig) == []


def test_window_new_episode_tells_again(rig: Rig) -> None:
    windowed(rig)
    assert rig.tick(None, tally=SEEN) == "W21"
    rig.shift(60)
    rig.fact(own_since=at(50))
    assert rig.tick(None, tally=FEW) == "W20"
    assert needed(rig) == ["at_reserve", "at_primary"] * 2
    assert rig.data().code == replace(OPEN, since=at(50), episode=at(50))


# ── закрытие окна ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("tally, v, why", [(TALLY, 3, "taken"), (Tally(("b",), (), ()), 1, "seen"),
                                           (SEEN, 3, "quorum"), (Tally(("a1",), ("a2",), ()), 3, "quorum")])
def test_window_closes_taken_seen_quorum(rig: Rig, tally: Tally, v: int, why: str) -> None:
    windowed(rig)
    rig.shift(9)
    rig.fact(v=v)
    assert rig.tick(None, tally=tally) == "W21"
    assert rig.data().code == replace(OPEN, open=False, closed=why, closed_at=at(9))
    assert rig.state() == "quiet" and shut(rig) == [why] and rig.effects() == []
    assert rig.told(w.CODE_SHUT)[0].fields == {"peer": "Beta", "me": "Alpha"}


def test_window_close_untold_silent(rig: Rig) -> None:
    rig.fact(peer_admin_open=False)
    windowed(rig)
    assert rig.tick(None, tally=SEEN) == "W21"
    assert shut(rig) == [] and rig.data().code.closed == "quorum"
    gone = fire(row(CandData(peer=FORM, code=OPEN), "code"), ct(None, tally=SEEN), snap(peer_admin=False))
    assert gone.emits == () and got(gone).code.open is False       # сказано было, а говорить уже некому


def test_window_close_without_me_field(rig: Rig) -> None:
    rig.fact(me="")
    windowed(rig)
    assert rig.tick(None, tally=SEEN) == "W21"
    assert rig.told(w.CODE_SHUT)[0].fields == {"peer": "Beta"}


def test_window_by_link_not_closed_by_votes() -> None:
    linked = row(CandData(peer=FORM, code=replace(OPEN, by="link")), "code")
    for tally in (SEEN, TALLY, FEW):
        assert which(linked, ct(None, tally=tally), snap()) == ""
    # окно ничьей голоса не закрывают: его ведут правила ничьей (строки ниже окна по голосам)
    assert which(row(CandData(peer=FORM, code=replace(OPEN, by="tie")), "code"), ct(None, tally=SEEN), snap()) == "T25w"


def test_window_kept_while_nobody_sees(rig: Rig) -> None:
    windowed(rig)
    assert rig.tick(None, tally=FEW) == "" and rig.tick(None, tally=Tally((), (), NODES)) == ""
    assert rig.data().code == OPEN and shut(rig) == []
    told = CandData(peer=FORM, code=OPEN, tie=CandTie(since=NOW, told=True))
    assert which(row(told, "code"), ct(None, tally=SEEN), snap()) == "T25g"    # сказанную ничью ведут её правила


def test_manual_then_window_next_tick(rig: Rig) -> None:
    windowed(rig)
    rig.fact(block="manual_dns")
    assert rig.tick(Confirm(NODES, n=1)) == "T07m"
    assert rig.tick(None, tally=SEEN, no_since=None) == "T11" and rig.data().code.open
    assert rig.tick(None, tally=SEEN, no_since=None) == "W21"
    assert rig.data().code.closed == "quorum" and rig.data().manual is None


def test_decision_same_tick_keeps_window(rig: Rig) -> None:
    windowed(rig)
    assert rig.tick(Confirm(NODES, n=1), confirming=True) == "T06"
    assert rig.tick(None, confirming=True) == "" and rig.tick(None, tally=SEEN, confirming=True) == ""
    assert rig.data().code == OPEN and rig.state() == "code" and shut(rig) == []


def test_rel_closes_quorum_window(rig: Rig) -> None:
    windowed(rig)
    assert rig.tick(Confirm(NODES, n=1), confirming=True) == "T06"
    rig.shift(15)
    assert rig.tick(Rel(NODES)) == "T12"
    d = rig.data()
    assert d.code == replace(OPEN, open=False, closed="quorum", closed_at=at(15)) and d.taking is None
    assert shut(rig) == ["quorum"] and rig.state() == "quiet"
    linked = replace(taken("confirm"), code=replace(OPEN, by="link"))
    nxt = fire(row(linked, "code"), ct(Rel(NODES)), snap())
    assert got(nxt).code == linked.code and nxt.emits == ()         # окно по линку ведёт свой шаг такта


def test_own_view_back_closes_quorum_window(rig: Rig) -> None:
    windowed(rig)
    assert rig.tick(Confirm(NODES, n=1), confirming=True) == "T06"
    rig.fact(own="see")
    rig.shift(4)
    assert rig.tick(None, confirming=True) == "T12o"
    assert rig.data().code == replace(OPEN, open=False, closed="quorum", closed_at=at(4))
    assert shut(rig) == ["quorum"] and rig.said("QRel") == qrel(1, 2)


def test_machine_lost_keeps_window(rig: Rig) -> None:
    windowed(rig)
    assert rig.tick(Confirm(NODES, n=1), confirming=True) == "T06"
    assert rig.tick(None, confirming=False, decided=False) == "T12r"
    assert rig.data().code == OPEN and rig.data().taking is None and shut(rig) == []
    held = row(replace(taken("confirm"), code=OPEN), "code")
    assert which(held, qt(), snap(exists=False)) == "T04"
    assert got(fire(held, qt(), snap(exists=False))).code == OPEN
    assert got(fire(held, ct(None, confirming=True), snap(v=1))).code == OPEN  # и один голосующий окна не трогает


@pytest.mark.parametrize("kind, said", [("dead", ["taken"]), ("rf", ["taken"]), ("button", []), ("code", []),
                                        (None, [])])
def test_hosting_closes_window(rig: Rig, kind: str | None, said: list[str]) -> None:
    windowed(rig)
    rig.shift(6)
    rig.fact(inn=inn("serving", kind=kind))
    assert rig.refresh() == "W35"
    assert rig.data().code == replace(OPEN, open=False, closed="taken", closed_at=at(6))
    assert shut(rig) == said and rig.state() == "quiet"
    for state in ("opening", "cloning", "holding", "releasing"):
        assert which(row(CandData(peer=FORM, code=OPEN), "code"), qt(), snap(inn=inn(state))) == "W35"
    assert which(row(CandData(peer=FORM, code=OPEN), "code"), qt(), snap(inn=inn("relaying"))) == ""


def test_event_me_falls_back_to_line(rig: Rig) -> None:
    rig.fact(me="")
    windowed(rig)
    assert [e.fields["me"] for e in rig.told(w.CODE_NEEDED)] == ["b", "b"]
    other = fire(row(), ct(None, tally=FEW), snap(me="", side="b"))
    assert [e.fields["me"] for e in other.emits] == ["a", "a"]
    assert FACTS.me == "Alpha"
