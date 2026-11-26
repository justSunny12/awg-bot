"""Автомат `quorum_cand`: точки ключа кворума — просьба точки и её повтор, приём точек, счёт «точек хватает», запуск
процесса открытия и его несостоявшийся запуск, уход к окну аварийного кода."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from awgbot.agent.quorum.model import Rel, Tally
from awgbot.agent.reserve.fsm.table import Event, GwSay, Send
from awgbot.agent.reserve.quorum import cand_win as w
from awgbot.agent.reserve.quorum.cand_model import NEED_RETRY_S, CodeWin, OpenReady, ShareIn
from awgbot.agent.reserve.quorum.cand_points import enough
from awgbot.agent.reserve.take.model import QuorumOpen
from awgbot.agent.wire.quorum.words import QMem, QNeed
from tests5.reserve.qcand._make import (FACTS, FORM, NODES, NOW, PQ, WP, Rig, at, fire, got, inn, make, qt, row, snap,
                                        taken, which)

DUE = 2 * NEED_RETRY_S
FEW = Tally((), ("a1",), ("a2",))
SHARE = "gw:qshare"
INPUT = "take:input"


def qneed(*slots: int, since: str = NOW) -> list[dict[str, Any]]:
    return [{"slot": s, "mine": False, "once": True, "l": "a", "q_gen": 3, "since": since, "qf": "dummyqf"}
            for s in slots]


def qrel(*slots: int, e: int = 4) -> list[dict[str, Any]]:
    return [{"slot": s, "mine": False, "once": True, "l": "a", "e": e} for s in slots]


def stage(rig: Rig) -> str:
    taking = rig.data().taking
    return taking.stage if taking is not None else ""


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    r = make(tmp_path)
    r.fact(st_g=1)
    assert r.send(WP, QMem("a", 1, FORM.members)) == "T01"
    return r


def launched(rig: Rig) -> Rig:
    """Точек хватило (точка шлюза и своя), процесс открытия запущен."""
    rig.to_points()
    assert rig.share(1) == "P39" and rig.ready() == "P40"
    return rig


# ── просьба точки ────────────────────────────────────────────────────────────
def test_points_first_need_goes_to_nodes(rig: Rig) -> None:
    rig.to_points()
    rig.shift(5)
    assert rig.refresh() == "P16"
    assert rig.said("QNeed") == qneed(1, 2)
    assert rig.data().need_at == at(5) and stage(rig) == "points" and rig.events.kinds() == []
    nxt = fire(row(taken("points", no_since=None, nodes=("a2", "b", "a7"))), qt(), snap(now=at(9)))
    word = QNeed(l="a", q_gen=3, since=at(9), qf="dummyqf")         # начало большинства не записано — «сейчас»
    assert nxt.effects == (GwSay(2, word, mine=False, once=True), GwSay(7, word, mine=False, once=True))
    assert (nxt.emits, nxt.sends) == ((), ()) and got(nxt).need_at == at(9)


def test_need_arms_without_peer_keys(rig: Rig) -> None:
    rig.fact(pq=None)
    rig.to_points()
    assert rig.refresh() == "P16"
    assert rig.said("QNeed") == [] and rig.data().need_at == NOW
    for facts in ({"pq": replace(PQ, qf="")}, {"side": None}):
        nxt = fire(row(taken("points")), qt(), snap(now=at(4), **facts))
        assert nxt.effects == () and got(nxt).need_at == at(4)


def test_need_waits_while_in_opening(rig: Rig) -> None:
    rig.to_points()
    rig.fact(inn=inn("opening"))
    assert rig.refresh() == ""
    assert rig.data().need_at is None and rig.effects() == []


def test_need_repeats_after_two_retries(rig: Rig) -> None:
    rig.to_points()
    assert rig.refresh() == "P16"
    rig.fact(own="see")
    rig.shift(NEED_RETRY_S)
    assert rig.refresh() == ""
    rig.shift(NEED_RETRY_S - 1)
    assert rig.refresh() == "" and rig.data().need_at == NOW
    rig.shift(1)
    assert rig.refresh() == "P17"
    assert rig.said("QNeed") == qneed(1, 2) + qneed(1, 2) and rig.data().need_at == at(DUE)
    assert rig.refresh() == ""


def test_points_to_code_when_own_blind_no(rig: Rig) -> None:
    rig.to_points()
    assert rig.refresh() == "P16"
    rig.shift(DUE)
    assert rig.refresh() == "P17c"
    d = rig.data()
    assert d.taking is not None and (d.taking.stage, d.taking.paused, d.taking.nodes) == ("code", False, NODES)
    assert d.code == CodeWin(open=True, since=NOW, episode=NOW, by="quorum", told=True)
    assert (d.stage_at, rig.state()) == (at(DUE), "code")
    mine, theirs = rig.told(w.CODE_NEEDED)
    assert (mine.variant, theirs.variant) == ("at_reserve", "at_primary")
    for said in (mine, theirs):
        assert [said.fields[k] for k in ("no", "voters", "threshold", "reason", "since")] == [3, 3, 2, "short", NOW]
    nxt = fire(row(taken("points", need_at=NOW, no_since=at(2))), qt(), snap(now=at(DUE), own_since=None))
    assert got(nxt).code.since == at(2)                             # своего момента нет — начало большинства «нет»


def test_points_to_code_without_code_box(rig: Rig) -> None:
    rig.fact(code_block="no_data", code_box=False)
    rig.to_points()
    assert rig.refresh() == "P16"
    rig.shift(DUE)
    assert rig.refresh() == "P17c" and rig.data().code.open


def test_points_repeat_when_own_sees(rig: Rig) -> None:
    rig.to_points()
    assert rig.refresh() == "P16"
    rig.fact(own="held")
    rig.shift(DUE + 7)
    assert rig.refresh() == "P17"
    assert stage(rig) == "points" and not rig.data().code.open and rig.events.kinds() == []


def test_points_repeat_when_window_open(rig: Rig) -> None:
    assert rig.tick(None, tally=FEW) == "W20"
    rig.to_points()
    assert rig.refresh() == "P16"
    rig.shift(DUE)
    assert rig.refresh() == "P17"
    assert stage(rig) == "points" and len(rig.told(w.CODE_NEEDED)) == 2
    pending = replace(taken("points", need_at=NOW), code=CodeWin(open=False, pending=True))
    assert which(row(pending), qt(), snap(now=at(DUE), inn=inn("relaying"))) == "T30"   # не окно: код уже введён


# ── приём точек ──────────────────────────────────────────────────────────────
def test_share_collected(rig: Rig) -> None:
    rig.to_points()
    assert rig.share(1) == "P39" and rig.data().points == (2,)
    assert rig.share(2) == "P39" and rig.data().points == (2, 3)
    assert rig.effects() == [] and rig.events.kinds() == [] and stage(rig) == "points"


def test_share_twice_once(rig: Rig) -> None:
    rig.to_points()
    assert rig.share(1) == "P39" and rig.share(1) == ""
    assert rig.data().points == (2,)


def test_share_other_generation_ignored(rig: Rig) -> None:
    rig.to_points()
    assert rig.share(1, q_gen=4) == "" and rig.share(1, q_gen=2) == ""
    assert rig.data().points == ()


def test_share_other_print_ignored(rig: Rig) -> None:
    rig.to_points()
    assert rig.share(1, qf="otherqf") == "" and rig.data().points == ()


def test_share_wrong_x_for_slot_ignored(rig: Rig) -> None:
    rig.to_points()
    assert rig.share(1, x=3) == "" and rig.share(2, x=2) == "" and rig.share(1, x=1) == ""
    assert rig.data().points == ()


@pytest.mark.parametrize("name", ["confirm", "ask", "code"])
def test_share_outside_points_ignored(rig: Rig, name: str) -> None:
    assert rig.share(1) == ""                                       # решения нет
    assert which(row(taken(name)), Event(SHARE, ShareIn(1, 2, 3, "dummyqf")), snap()) == ""
    assert which(row(taken("points")), Event(SHARE, ShareIn(1, 2, 3, "dummyqf")), snap()) == "P39"
    assert which(row(taken("points")), Event(SHARE, OpenReady("ab12")), snap()) == ""


def test_share_after_launch_ignored(rig: Rig) -> None:
    launched(rig)
    assert rig.share(2) == "" and rig.data().points == (2,)


def test_share_without_peer_keys_ignored(rig: Rig) -> None:
    rig.to_points()
    rig.fact(pq=None)
    assert rig.share(1, q_gen=3, qf="dummyqf") == "" and rig.share(1) == ""
    assert rig.data().points == ()


# ── точек хватает ────────────────────────────────────────────────────────────
def test_enough_exact_threshold() -> None:
    x = replace(FACTS, pq=replace(PQ, thr=3))
    assert enough(taken("points", points=(2, 3)), x) is True       # две точки шлюзов и своя — ровно порог
    assert enough(taken("points", points=(2,)), x) is False
    assert enough(taken("points", points=(2, 3, 4)), replace(x, own="see")) is True


@pytest.mark.parametrize("own, mine, ok", [("uns", True, True), ("see", True, False), ("sus", True, False),
                                           ("held", True, False), ("new", True, False), ("uns", False, False)])
def test_enough_counts_own_point_only_when_own_uns(own: str, mine: bool, ok: bool) -> None:
    x = replace(FACTS, own=own, pq=replace(PQ, own=mine))          # type: ignore[arg-type]
    assert enough(taken("points", points=(2,)), x) is ok
    assert enough(taken("points", points=(2, 3)), x) is True


def test_enough_needs_box() -> None:
    d = taken("points", points=(2, 3, 4))
    assert enough(d, replace(FACTS, pq=replace(PQ, box=False))) is False
    assert enough(d, replace(FACTS, pq=None)) is False
    assert enough(d, FACTS) is True


def test_enough_zero_threshold() -> None:
    assert enough(taken("points", points=(2, 3)), replace(FACTS, pq=replace(PQ, thr=0))) is False


# ── запуск открытия ──────────────────────────────────────────────────────────
def test_input_launches_open(rig: Rig) -> None:
    rig.to_points()
    assert rig.share(1) == "P39"
    rig.shift(7)
    assert rig.ready("cd34") == "P40"
    assert rig.opens == [QuorumOpen(oid="cd34", kind="dead", at=at(7))]
    d = rig.data()
    assert (d.moved_by, stage(rig), d.stage_at, d.points) == ("quorum", "opened", at(7), (2,))
    assert d.took is not None and rig.effects() == [] and rig.events.kinds() == []
    nxt = fire(row(taken("points", points=(2,))), Event(INPUT, OpenReady("ef56")), snap(now=at(3)))
    assert nxt.sends == (Send("in", Event("quorum:open", QuorumOpen(oid="ef56", kind="dead", at=at(3)))),)
    assert (nxt.effects, nxt.emits) == ((), ())


def test_input_kind_rf(rig: Rig) -> None:
    rig.fact(own="see")
    rig.to_points()
    assert rig.share(1) == "P39" and rig.ready() == ""              # своя точка при своём «вижу» в счёт не идёт
    assert rig.share(2) == "P39" and rig.ready() == "P40"
    assert [o.kind for o in rig.opens] == ["rf"]


def test_input_not_enough_no_transition(rig: Rig) -> None:
    rig.fact(pq=replace(PQ, thr=3))
    rig.to_points()
    assert rig.ready() == ""
    assert rig.share(1) == "P39" and rig.ready() == ""
    assert rig.opens == [] and stage(rig) == "points" and rig.data().moved_by is None


def test_input_while_in_busy_no_transition(rig: Rig) -> None:
    rig.to_points()
    assert rig.share(1) == "P39"
    rig.fact(inn=inn("opening"))
    assert rig.ready() == "" and rig.opens == [] and stage(rig) == "points"


@pytest.mark.parametrize("name", ["confirm", "ask", "code", "opened"])
def test_input_outside_points_no_transition(rig: Rig, name: str) -> None:
    assert rig.ready() == ""                                        # решения нет
    ready = Event(INPUT, OpenReady("ab12"))
    assert which(row(taken(name, points=(2, 3))), ready, snap()) == ""
    assert which(row(taken("points", points=(2, 3))), ready, snap()) == "P40"
    assert which(row(taken("points", points=(2, 3))), Event(INPUT), snap()) == ""


def test_opened_not_started_releases(rig: Rig) -> None:
    assert rig.tick(None, tally=FEW) == "W20"
    launched(rig)
    window = rig.data().code
    assert rig.refresh() == "P18"
    d = rig.data()
    assert (d.taking, d.took, d.points, d.stage_at) == (None, None, (), None)
    assert d.code == window and window.open and rig.state() == "code"
    assert rig.said("QRel") == qrel(1, 2) and rig.told(w.CODE_SHUT) == []
    assert d.moved_by == "quorum"                                   # отметка запуска срывом не снимается


def test_opened_kept_while_in_runs(rig: Rig) -> None:
    launched(rig)
    for state in ("opening", "cloning", "serving_wait"):
        rig.fact(inn=inn(state))
        assert rig.refresh() == ""
    assert stage(rig) == "opened" and rig.effects() == []


def test_opened_survives_restart_and_rel(rig: Rig) -> None:
    launched(rig)
    before = rig.data()
    rig.restart()
    assert rig.tick(None, confirming=False, decided=False) == ""
    assert rig.tick(Rel(NODES)) == ""
    rig.fact(exists=False, inn=inn("opening"))
    assert rig.refresh() == ""
    assert rig.data() == before and rig.effects() == []


def test_release_clears_points(rig: Rig) -> None:
    rig.to_points()
    assert rig.share(1) == "P39" and rig.share(2) == "P39"
    assert rig.tick(Rel(NODES)) == "T12"
    assert rig.data().points == () and rig.data().taking is None


def test_served_clears_points(rig: Rig) -> None:
    rig.to_points()
    assert rig.share(1) == "P39"
    assert rig.send("in:serving") == "I01"
    assert rig.data().points == () and rig.data().taking is None and rig.effects() == []
    held = row(taken("points", points=(2,)))
    assert which(held, qt(), snap(inn=inn("serving"))) == "T35"
    assert got(fire(held, qt(), snap(inn=inn("serving")))).points == ()
