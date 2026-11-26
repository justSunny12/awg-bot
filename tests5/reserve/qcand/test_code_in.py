"""Автомат `quorum_cand`: ввод аварийного кода и исход процесса открытия по коду — окно закрыто до запуска, решение
пути по коду, счёт попыток, отказ процесса, «приём не пошёл», перезапуск, слова перехода со сменой состояния."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, get_args

import pytest

from awgbot.agent.quorum.model import Confirm, Rel, Tally
from awgbot.agent.reserve.fsm.table import Event, GwSay
from awgbot.agent.reserve.fsm.views import Taking
from awgbot.agent.reserve.model import CODE_WRONG, MoveFail
from awgbot.agent.reserve.quorum import cand_take as tk
from awgbot.agent.reserve.quorum import cand_win as w
from awgbot.agent.reserve.quorum.cand_model import CODE_TRIES, CODE_WINDOW_S, CandData, CodeWin, InFailed, Took
from awgbot.agent.reserve.take.model import CodeIn
from awgbot.agent.wire.quorum.words import QMem, QTake
from tests5.reserve.qcand._make import (FORM, NODES, NOW, WP, Rig, asking, at, fire, got, inn, make, qt, row, snap,
                                        taken, which)

FEW = Tally((), ("a1",), ("a2",))
OPEN = CodeWin(open=True, since=NOW, episode=NOW, by="quorum", told=True)
USED = replace(OPEN, open=False, closed="used", pending=True)
WHY: MoveFail = get_args(MoveFail)[0]
CODE = "button:code_in"


def qrel(*slots: int, e: int = 4) -> list[dict[str, Any]]:
    return [{"slot": s, "mine": False, "once": True, "l": "a", "e": e} for s in slots]


def qtake(*slots: int, e: int = 4) -> list[dict[str, Any]]:
    return [{"slot": s, "mine": False, "once": True, "l": "a", "e": e, "n": 0, "how": "code"} for s in slots]


def failed(fail: str | None = "code_wrong") -> InFailed:
    return InFailed(why=WHY, by="code", fail=fail)                  # type: ignore[arg-type]


def typed(now: str = NOW) -> Event:
    return Event(CODE, CodeIn(oid="ab12", at=now))


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    r = make(tmp_path)
    r.fact(st_g=1)
    assert r.send(WP, QMem("a", 1, FORM.members)) == "T01"
    return r


def windowed(rig: Rig) -> Rig:
    assert rig.tick(None, tally=FEW) == "W20"
    return rig


def entered(rig: Rig) -> Rig:
    """Окно открыто по голосам, код введён: исход процесса впереди."""
    windowed(rig)
    assert rig.code_in() == "T29"
    return rig


# ── ввод кода ────────────────────────────────────────────────────────────────
def test_code_in_closes_before_launch(rig: Rig) -> None:
    windowed(rig)
    rig.fact(gw_live=("a2", "a3"), own_e=5)
    rig.shift(20)
    assert rig.code_in() == "T29"
    d = rig.data()
    assert d.code == CodeWin(open=False, since=NOW, episode=NOW, by="quorum", told=True, closed="used",
                             closed_at=at(20), pending=True, tries=())
    assert (d.moved_by, d.stage_at) == ("code", at(20))
    assert d.taking == Taking(e=5, nodes=("a2", "a3"), stage="code", paused=False, busy=0, ok=(), n=0)
    assert d.took == Took(l="a", e=5, nodes=("a2", "a3"))
    assert rig.state() == "quiet" and len(rig.events.kinds()) == 2
    assert rig.said("QTake") == qtake(2, 3, e=5) and len(rig.effects()) == 2
    old = replace(taken("confirm", e=3, nodes=("a1",), ok=("a1",), busy=2), code=OPEN)
    nxt = fire(row(old, "code"), typed(), snap(now=at(1)))
    assert got(nxt).taking == replace(old.taking, stage="code") and got(nxt).took == old.took
    assert nxt.effects == (GwSay(1, QTake(l="a", e=3, n=0, how="code"), mine=False, once=True),)
    assert (nxt.emits, nxt.sends) == ((), ())


def test_code_in_says_take_to_decision_nodes() -> None:
    # решения не было: шлюзы основы с живым каналом, эпоха своего голосующего; слова — по возрастанию имени узла
    word = QTake(l="a", e=7, n=0, how="code")
    nxt = fire(row(CandData(peer=FORM, code=OPEN), "code"), typed(), snap(gw_live=("a3", "a1"), own_e=7))
    assert nxt.effects == (GwSay(1, word, mine=False, once=True), GwSay(3, word, mine=False, once=True))
    # решение шло: его узлы и его эпоха, а не нынешние
    old = replace(taken("ask", e=3, nodes=("a2",)), code=OPEN)
    kept = fire(row(old, "code"), typed(), snap(gw_live=("a1", "a3"), own_e=9))
    assert kept.effects == (GwSay(2, QTake(l="a", e=3, n=0, how="code"), mine=False, once=True),)


@pytest.mark.parametrize("facts", [{"gw_live": ()}, {"side": None}, {"own_e": None}],
                         ids=["no-nodes", "no-line", "no-voter"])
def test_code_in_without_nodes_or_line_no_words(facts: dict[str, Any]) -> None:
    nxt = fire(row(CandData(peer=FORM, code=OPEN), "code"), typed(), snap(**facts))
    assert nxt.effects == () and got(nxt).code.pending
    # линии нет — слова нет и узлам шедшего решения
    old = replace(taken("ask"), code=OPEN)
    assert fire(row(old, "code"), typed(), snap(side=None)).effects == ()


def test_code_in_keeps_paused_mark(rig: Rig) -> None:
    rig.fact(block="damper", own_e=4)
    assert rig.tick(Confirm(NODES, n=1)) == "T08"
    rig.fact(own_e=9)                                               # узлы — под эпохой записанного решения
    assert rig.code_in() == "T29"
    d = rig.data()
    assert d.taking == Taking(e=4, nodes=NODES, stage="code", paused=True, busy=0)
    assert d.took == Took(l="a", e=4, nodes=NODES) and d.auto_block == "damper"


def test_code_in_without_own_voter_no_nodes(rig: Rig) -> None:
    windowed(rig)
    rig.fact(own_e=None)
    assert rig.code_in() == "T29"
    d = rig.data()
    assert d.taking == Taking(e=0, nodes=(), stage="code", paused=False, busy=0) and d.took is None
    lone = got(fire(row(CandData(peer=FORM, code=OPEN), "code"), typed(), snap(side=None)))
    assert lone.taking is not None and lone.taking.nodes == () and lone.took is None
    none = got(fire(row(CandData(peer=FORM, code=OPEN), "code"), typed(), snap(gw_live=())))
    assert none.taking is not None and none.taking.e == 4 and none.took is None


def test_code_in_closed_window_ignored(rig: Rig) -> None:
    assert rig.code_in() == ""
    windowed(rig)
    assert rig.send(CODE) == "" and rig.send(CODE, failed()) == ""
    assert rig.tick(None, tally=Tally(("a1",), (), ())) == "W21"
    assert rig.code_in() == "" and rig.data().taking is None


def test_code_in_while_pending_ignored(rig: Rig) -> None:
    entered(rig)
    before = rig.data()
    assert rig.code_in() == "" and rig.data() == before


def test_code_in_limit_ignored(rig: Rig) -> None:
    windowed(rig)
    for n in range(CODE_TRIES):
        rig.shift(10)
        assert rig.code_in() == "T29" and rig.send("in:failed", failed()) == "T31"
        assert len(rig.data().code.tries) == n + 1
    assert rig.code_in() == ""
    d = rig.data()
    assert d.code.open and not d.code.pending and d.taking is None
    assert [e.fields["left"] for e in rig.told(w.CODE_BAD)] == [2, 1, 0]


def test_code_in_old_tries_expire() -> None:
    full = CandData(peer=FORM, code=replace(OPEN, tries=(at(0), at(1), at(2))))
    assert which(row(full, "code"), typed(), snap(now=at(CODE_WINDOW_S - 1))) == ""
    edge = fire(row(full, "code"), typed(), snap(now=at(CODE_WINDOW_S)))        # ровно на краю — уже не в счёт
    assert got(edge).code.tries == (at(1), at(2)) and got(edge).code.pending


# ── исход процесса по коду ───────────────────────────────────────────────────
@pytest.mark.parametrize("fail", sorted(CODE_WRONG))
def test_code_wrong_counts_try(rig: Rig, fail: str) -> None:
    entered(rig)
    rig.shift(5)
    assert rig.send("in:failed", failed(fail)) == "T31"
    d = rig.data()
    assert d.code == replace(OPEN, tries=(at(5),)) and rig.state() == "code"
    assert (d.taking, d.took, d.moved_by) == (None, None, "code")
    assert [e.fields for e in rig.told(w.CODE_BAD)] == [{"left": 2}] and rig.told(w.CODE_FAILED) == []
    assert rig.said("QRel") == qrel(1, 2)


def test_code_open_failed_no_try(rig: Rig) -> None:
    entered(rig)
    assert rig.send("in:failed", failed("zone")) == "T31"
    assert rig.data().code == OPEN and rig.told(w.CODE_BAD) == []
    assert [e.fields for e in rig.told(w.CODE_FAILED)] == [{"peer": "Beta", "reason": "zone"}]
    plain = fire(row(CandData(peer=FORM, code=USED)), Event("in:failed", failed(None)), snap())
    assert [e.fields for e in plain.emits] == [{"peer": "Beta", "reason": WHY}]


@pytest.mark.parametrize("fail", ["code_wrong", "zone"])
def test_code_failed_without_peer_admin_silent(rig: Rig, fail: str) -> None:
    entered(rig)
    rig.fact(peer_admin=False)
    rig.shift(3)
    assert rig.send("in:failed", failed(fail)) == "T31"
    assert rig.told(w.CODE_BAD) == [] and rig.told(w.CODE_FAILED) == []
    assert rig.data().code.tries == ((at(3),) if fail == "code_wrong" else ()) and rig.data().code.open


def test_in_failed_without_pending_plain_release(rig: Rig) -> None:
    windowed(rig)
    assert rig.tick(Confirm(NODES, n=1), confirming=True) == "T06"
    assert rig.send("in:failed", failed()) == "I02f"
    d = rig.data()
    assert d.taking is None and d.code == OPEN and rig.told(w.CODE_BAD) == []
    assert rig.said("QRel") == qrel(1, 2)
    assert which(row(CandData(peer=FORM, code=USED)), Event("in:failed"), snap()) == ""


def test_in_idle_reopens_without_try(rig: Rig) -> None:
    entered(rig)
    rig.shift(8)
    assert rig.send("in:idle") == "T31i"
    d = rig.data()
    assert d.code == OPEN and (d.taking, d.took, d.points) == (None, None, ()) and rig.state() == "code"
    assert rig.said("QRel") == qrel(1, 2) and len(rig.events.kinds()) == 2


def test_code_not_started_reopens_on_refresh(rig: Rig) -> None:
    entered(rig)
    rig.fact(inn=inn("opening"))
    assert rig.refresh() == ""
    rig.fact(inn=inn("relaying"))
    assert rig.refresh() == "T30"
    assert rig.data().code == OPEN and rig.data().taking is None
    assert rig.said("QRel") == qrel(1, 2) and len(rig.events.kinds()) == 2


def test_pending_blocks_settle_drop(rig: Rig) -> None:
    entered(rig)
    before = rig.data()
    assert rig.tick(None, confirming=False, decided=False) == ""
    assert rig.tick(Rel(NODES)) == ""
    assert tk.g_no_machine(rig.row(), qt(), snap(exists=False)) is False
    assert rig.data() == before and rig.said("QRel") == [] and rig.said("QTake") == qtake(1, 2)
    loose = row(replace(before, code=replace(before.code, pending=False)))
    assert tk.g_no_machine(loose, qt(), snap(exists=False)) is True


@pytest.mark.parametrize("state", ["serving", "releasing"])
def test_serving_clears_pending(rig: Rig, state: str) -> None:
    entered(rig)
    assert rig.send("in:serving") == "I01"
    assert rig.data().code.pending and rig.data().taking is None
    assert rig.said("QRel") == [] and rig.said("QTake") == qtake(1, 2)
    rig.fact(inn=inn(state, kind="code"))
    assert rig.refresh() == "W35p"
    assert rig.data().code == replace(USED, pending=False, closed_at=NOW)
    assert rig.refresh() == "" and rig.events.kinds() == [(w.CODE_NEEDED, "at_reserve"), (w.CODE_NEEDED, "at_primary")]


# ── перезапуск, удаление пары ────────────────────────────────────────────────
def test_code_window_survives_restart(rig: Rig) -> None:
    windowed(rig)
    before = rig.data()
    rig.restart()
    assert rig.data() == before and rig.state() == "code"
    assert rig.tick(None, tally=FEW) == "" and rig.code_in() == "T29"


def test_pending_survives_restart(rig: Rig) -> None:
    entered(rig)
    before = rig.data()
    rig.restart()
    assert rig.data() == before and before.code.pending
    assert rig.code_in() == "" and rig.send("in:failed", failed()) == "T31"


def test_unpair_drops_open_window_silently(rig: Rig) -> None:
    windowed(rig)
    assert rig.send("unpair") == "T50"
    assert rig.data() == CandData() and rig.state() == "off" and rig.told(w.CODE_SHUT) == []


# ── слова перехода, меняющего состояние строки ───────────────────────────────
def test_own_words_survive_state_change(rig: Rig) -> None:
    entered(rig)
    assert rig.state() == "quiet"
    assert rig.send("in:failed", failed()) == "T31"
    assert rig.state() == "code" and rig.said("QRel") == qrel(1, 2)             # окно открылось — свои слова ждут
    rig.fact(own_e=6)
    assert rig.tick(Confirm(NODES, n=1), confirming=True) == "T06"
    assert rig.tick(Rel(NODES)) == "T12"
    assert rig.state() == "quiet" and rig.said("QRel") == qrel(1, 2, e=6)       # окно закрылось — свои слова ждут


def test_state_change_drops_earlier_words(rig: Rig) -> None:
    asking(rig)
    assert len(rig.said("Ask")) == 1
    rig.fact(active=False, peer_alive=False, down_since=NOW)
    rig.shift(w.up_s(rig.x))
    assert rig.link() == "T32" and rig.state() == "code"
    assert rig.said("Ask") == []
