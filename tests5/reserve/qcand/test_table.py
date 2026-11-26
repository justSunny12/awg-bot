"""Автомат `quorum_cand`: таблица целиком — номера, события, порядок выбора, проекция, начальная строка."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import get_args

import pytest

from awgbot.agent.quorum.model import Confirm, Take, Tie
from awgbot.agent.reserve.fsm.views import CandEvent, CandView, Taking
from awgbot.agent.reserve.quorum import cand_table
from awgbot.agent.reserve.quorum.cand_model import (CAND_STATES, CandData, CandTableEvent, CandTick, CandTie, CodeWin,
                                                    TakeReply)
from awgbot.agent.reserve.quorum.cand_moves import Snap
from awgbot.agent.reserve.quorum.cand_table import EVENTS, KEY, TABLE, view
from awgbot.agent.reserve.quorum.model import QuoTick
from awgbot.agent.wire.pair.words import AskNo
from awgbot.agent.wire.quorum.words import QMemOk
from tests5.reserve.qcand._make import FACTS, FORM, NODES, NOW, TALLY, TC, TQ, WP, Rig, at, make, row

NEW = ("T01a", "Q01", "T06r", "T07m", "T12r", "G01", "G02", "I01", "I02f", "I02i", "T35", "T08r", "W22", "W12p", "T30",
       "T31i", "P16", "P40", "T24a", "T25g", "T25w")
CHG = ("T06", "T06t", "T12", "T04", "T16a", "T16b", "T16c", "T38b", "T38q", "T50", "T29", "T31", "T32", "T33s", "T33l",
       "T33b", "T34", "P39", "T24", "T25", "T26", "T27")
REFRESH = ["T02", "W35", "W35p", "T30", "T35", "T27", "T04", "T16a", "T16b", "T16c", "P16", "P17c", "P17", "P18", "T01a",
           "T09"]
LINK = ["T34", "T33s", "T33l", "T32", "T33b"]


def ids(event: str | None = None) -> list[str]:
    return [t.id.rsplit(".", 1)[-1] for t in TABLE if event is None or t.event == event]


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return make(tmp_path)


def test_ids_unique_and_prefixed() -> None:
    full = [t.id for t in TABLE]
    assert len(set(full)) == len(full)
    assert all(i.startswith(KEY + ".") and i.count(".") == 1 for i in full)
    assert all(t.src == () for t in TABLE)


def test_events_cover_table() -> None:
    assert EVENTS == tuple(get_args(CandTableEvent)) + tuple(get_args(CandEvent))
    assert all(t.event in EVENTS or t.event == "unpair" for t in TABLE)
    assert {t.event for t in TABLE} >= set(get_args(CandEvent))


def test_tick_order() -> None:
    assert ids(TC) == ["T12", "T08r", "T06", "T06r", "T08", "T07m", "T07", "T06t", "T12r", "T12o", "W22", "W12p",
                       "T11", "W21", "W20", "T24", "T24a", "T25g", "T25", "T25w", "T26"]
    settle = ids(TC)[ids(TC).index("T12r"):]                        # строки сверки без шага — целиком и по порядку
    assert settle == ["T12r", "T12o", "W22", "W12p", "T11", "W21", "W20", "T24", "T24a", "T25g", "T25", "T25w", "T26"]


def test_refresh_order() -> None:
    assert ids(TQ) == REFRESH + LINK                                # шаг сверки, затем шаг сигнала по линку


def test_table_order_and_notes() -> None:
    assert ids() == (["T50", "T01", "Q01"] + ids(TC) + ["G01", "G02", "T38b", "T38q", "P39", "P40", "T29", "I01", "T31", "I02f", "T31i", "I02i"]
                     + ids(TQ))
    notes = {t.id.rsplit(".", 1)[-1]: t.note for t in TABLE}
    assert {n for n, note in notes.items() if note == "new"} == set(NEW)
    assert {n for n, note in notes.items() if note == "chg"} == set(CHG)
    assert all(note in ("", "new", "chg") for note in notes.values())


@pytest.mark.parametrize("tries, left", [(0, 3), (1, 2), (3, 0)])
def test_view_projection(tries: int, left: int) -> None:
    taking = Taking(e=4, nodes=NODES, stage="points", paused=False, busy=1, ok=("a1",), n=7)
    code = CodeWin(open=True, since=at(30), by="quorum", tries=tuple(at(40 + n) for n in range(tries)))
    d = CandData(peer=FORM, taking=taking, tie=CandTie(since=at(5), told=True), code=code)
    assert view(row(d, "code")) == CandView(state="code", taking=taking, tie_since=at(5), code_open=True,
                                            code_since=at(30), code_by="quorum", tries_left=left)
    quiet = replace(d, taking=None, tie=CandTie(since=at(5), told=False), code=CodeWin(open=False))
    assert view(row(quiet, "quiet")) == CandView(state="quiet", taking=None, tie_since=None, code_open=False,
                                                 code_since=None, code_by=None, tries_left=3)


def test_view_through_engine(rig: Rig) -> None:
    assert rig.engine.view(CandView) == CandView(state="off", taking=None, tie_since=None, code_open=False,
                                                 code_since=None, code_by=None, tries_left=3)
    rig.decided()
    assert rig.engine.view(CandView).taking == rig.data().taking


def test_view_unknown_state_is_off() -> None:
    assert view(row(CandData(), "bogus")).state == "off"
    assert [view(row(CandData(), s)).state for s in CAND_STATES] == list(CAND_STATES)


def test_tie_step_no_transition(rig: Rig) -> None:
    assert rig.tick(Tie()) == "" and rig.tick(Tie(over=True)) == ""
    rig.decided()
    assert rig.tick(Tie(), tie=True, confirming=True) == ""
    assert rig.rules() == ["T06"] and rig.effects() == []


def test_foreign_body_no_transition(rig: Rig) -> None:
    rig.decided()
    before = rig.data()
    tick = CandTick(step=Take(NODES), tally=TALLY, no_since=NOW, confirming=True, decided=False, tie=False)
    assert rig.send(WP, QMemOk("a", 1)) == "" and rig.send(WP) == ""
    assert rig.send(TC, QuoTick("refresh")) == "" and rig.send(TC) == ""
    assert rig.send(TQ, tick) == "" and rig.send(TQ) == ""
    assert rig.send(TQ, QuoTick("qmem")) == "" and rig.send(TQ, QuoTick("code_link_watch")) == ""
    assert rig.send("gw:qtake_ok") == "" and rig.send("gw:qtake_no", AskNo("busy")) == ""
    assert rig.tick(Take(NODES)) == "T06t"
    assert rig.send("word:ask_no") == "" and rig.send("word:ask_no", TakeReply("a1", 4, 7)) == ""
    assert rig.rules() == ["T06", "T06t"] and replace(rig.data(), taking=before.taking, asked=False) == before


def test_points_and_code_events_without_body_no_transition(rig: Rig) -> None:
    rig.decided()
    for kind in ("gw:qshare", "take:input", "button:code_in"):
        assert rig.send(kind) == ""
    assert rig.tick(Confirm(NODES, n=8)) == "T06r"


def test_spec_initial_row(rig: Rig) -> None:
    class Reader:
        def facts(self, cur: object) -> object:
            return FACTS

    spec = cand_table.spec(Reader(), rig.clock.clock)       # type: ignore[arg-type]
    first = spec.initial()
    assert (first.machine, first.state, first.step, first.episode, first.rev, first.due) == (KEY, "off", "", "", 0,
                                                                                            None)
    assert first.data == CandData() and first.entered == rig.now()
    assert (spec.key, spec.states, spec.events, spec.data) == (KEY, tuple(CAND_STATES), EVENTS, CandData)
    assert spec.table is TABLE
    rig.shift(7)
    with rig.kernel.tx() as cur:
        assert spec.facts(cur) == Snap(base=FACTS, now=at(7))
    assert rig.row().state == "off" and rig.data() == CandData()
