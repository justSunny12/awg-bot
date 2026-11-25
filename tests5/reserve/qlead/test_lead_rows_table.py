"""Таблица `quorum_lead` целиком: перечень строк, форма, приём движком, снимок перехода, проекция."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.fsm.views import LeadView
from awgbot.agent.reserve.quorum.lead_moves import Snap
from awgbot.agent.reserve.quorum.lead_table import EVENTS, KEY, TABLE, spec, view
from awgbot.agent.reserve.quorum.model import LEAD_STATES, Adopted, Armed, LeadData, LeadFacts, TieMark
from awgbot.agent.wire.quorum.words import QMemOk
from tests5.kit import FakeClock
from tests5.reserve.fsm._make import make
from tests5.reserve.qlead._rows import F_TOLD, FORM, NOW, facts, lead, qt, row, table_shape

# строки целевой таблицы, ставшие правилами под своим номером
ENTERED = {"T01", "T02", "T03", "T04a", "T04b", "T05c", "T06", "T07", "T08", "T13", "T17", "T20", "T23", "T25", "T26",
           "T27", "T28", "T29a", "T29b", "T31a", "T31b", "T32", "T33", "T34", "T35", "T36", "T37a", "T37b", "T37c",
           "T40", "T41", "T42", "T44", "T45", "T46", "T48", "T49", "T51a", "T51b", "T53"}
MERGED = {"T50a": "T50", "T50b": "T50", "T50c": "T50"}
LEFT = {"T05a", "T05b", "T10a", "T10b", "T11a", "T11b", "T12", "T13b", "T14a", "T14b", "T15", "T16", "T18", "T19",
        "T21", "T22", "T24", "T27b", "T30", "T33b", "T38", "T39", "T43", "T47", "T52", "T54", "T90"}
EXTRA = {"T05r", "T07r", "T08r", "T23w", "T27d", "T37cw", "T44j", "T46s", "T46r", "T46x", "T48g", "N01", "N02"}
TARGET_ROWS = 70


class Reader:
    def facts(self, cur: sqlite3.Cursor) -> LeadFacts:
        return facts()


def test_ids_match_the_target_list() -> None:
    ids = [t.id for t in TABLE]
    assert len(ids) == len(set(ids))
    assert all(i.startswith(KEY + ".") for i in ids)
    assert {i.split(".", 1)[1] for i in ids} == ENTERED | set(MERGED.values()) | EXTRA
    assert not ENTERED & LEFT and not ENTERED & EXTRA and not LEFT & set(MERGED)
    assert len(ENTERED) + len(MERGED) + len(LEFT) == TARGET_ROWS


def test_shape() -> None:
    table_shape(TABLE, LEAD_STATES, EVENTS)
    assert len(EVENTS) == len(set(EVENTS))


def test_engine_accepts_the_machine(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.engine.register(spec(Reader(), rig.clock.clock, due=rig.engine.due, me="alpha"), view=view)
    assert rig.engine.send(KEY, qt("refresh")) == KEY + ".T01"
    assert rig.engine.send(KEY, Event("word:quorum_pair", QMemOk("a", 1))) == KEY + ".T04a"
    stored = rig.row(KEY)
    assert stored.state == "leading"
    assert isinstance(stored.data, LeadData) and stored.data.active == stored.data.mine == FORM
    assert view(stored) == LeadView(state="leading", fenced=None, adopted=0, armed=False, tie_since=None, granted=0)


def test_snapshot_carries_now_name_and_waits(tmp_path: Path) -> None:
    rig = make(tmp_path)
    with rig.kernel.tx(immediate=True) as cur:
        s = spec(Reader(), rig.clock.clock, due=rig.engine.due, me="alpha").facts(cur)
        bare = spec(Reader(), rig.clock.clock).facts(cur)
    assert isinstance(s, Snap) and s.now == rig.clock.moment() and s.me == "alpha" and s.base == facts()
    assert s.wait_start is not None and s.wait_quiet is not None and s.wait_back is not None
    assert s.wait_back.mono < s.wait_start.mono < s.wait_quiet.mono
    assert s.wait_quiet.mono - s.wait_back.mono == 300 - 15
    assert isinstance(bare, Snap) and (bare.wait_start, bare.wait_quiet, bare.wait_back, bare.me) == (None,) * 3 + ("",)


def test_initial_row_and_view() -> None:
    first = spec(Reader(), FakeClock().clock).initial()
    assert (first.machine, first.state, first.data, first.due) == (KEY, "off", LeadData(), None)
    assert view(first) == LeadView(state="off", fenced=None, adopted=0, armed=False, tie_since=None, granted=0)
    d = lead(fenced=F_TOLD, adopted=Adopted(7, NOW, "b"), granted=3, armed=Armed(5, NOW), tie=TieMark(NOW, True))
    assert view(row("fenced", d)) == LeadView(state="fenced", fenced=F_TOLD, adopted=7, armed=True, tie_since=NOW,
                                              granted=3)
    assert view(row("leading", lead(tie=TieMark(NOW, False)))).tie_since is None
