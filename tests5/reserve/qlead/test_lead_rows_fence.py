"""Тест-строки `quorum_lead`: ограждение кворума, гость, пары нет, ничья."""
from __future__ import annotations

from dataclasses import replace
from typing import Any, get_args

import pytest

from awgbot.agent.quorum.model import OffCode
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.fsm.views import Fenced
from awgbot.agent.reserve.quorum.lead_fence import BRIEF_OFF
from awgbot.agent.reserve.quorum.model import LEAD_STATES, Adopted, Armed, GuestMembers, LeadData, TieMark
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.probe import ProbeInfo
from tests5.reserve.qlead._rows import (F_START, F_TOLD, FJRN, JRN, NOW, W_BACK, W_START, at, fire, got,
                                        lead, lt, off, qt, row, said, snap, which)

START = Event("start:quorum_leader_start")
GUEST_START = Event("start:quorum_guest_start")
FENCED_EVT = ("evt_reserveQuorum_fenced", "")
UNFENCED_EVT = ("evt_reserveQuorum_unfenced", "")
OTHER_OFF = next(c for c in get_args(OffCode) if c not in BRIEF_OFF)
TWO = MembersForm("a", 1, ("a", "b"))                     # голосующий один
ORPHAN: dict[str, Any] = {"paired": False, "side": None, "members": None, "leader": False}


def test_brief_off_codes_are_of_the_contract() -> None:
    assert set(BRIEF_OFF) <= set(get_args(OffCode))


# ── старт ────────────────────────────────────────────────────────────────────
def test_t25_start_fences_until_first_majority() -> None:
    assert which(row(), START, snap()) == "T25"
    nxt = fire(row(), START, snap())
    assert nxt.row.state == "fenced"
    assert got(nxt).fenced == Fenced(since=NOW, told=False, start=True, hold=False)
    assert (nxt.role, nxt.role_why, nxt.emits) == ("fenced", "fence_start", ())
    assert nxt.row.due is None


@pytest.mark.parametrize("kw", [{"leader": False}, {"q2": True}, {"out": "away"}, {"off": (off("keys"),)},
                                {"guest": True}, {"jrn": replace(JRN, holder="peer")}, {"paired": False}])
def test_t25_guards(kw: dict[str, Any]) -> None:
    assert which(row(), START, snap(**kw)) == ""


def test_t25_guards_by_row() -> None:
    assert which(row("leading", lead(active=TWO, mine=TWO)), START, snap()) == ""
    assert which(row("leading", lead(adopted=Adopted(7, NOW, "b"))), START, snap()) == ""
    assert which(row("fenced", lead(fenced=F_TOLD)), START, snap(jrn=FJRN)) == ""


def test_t26_first_tick_of_new_machine() -> None:
    ev = lt(fresh=True, fenced=True, starting=True)
    assert which(row(), ev, snap()) == "T26"
    nxt = fire(row(), ev, snap())
    assert nxt.row.state == "fenced" and got(nxt).fenced == Fenced(since=NOW, told=False, start=True, hold=False)
    assert (nxt.role, nxt.role_why) == ("fenced", "fence_start") and nxt.row.due is None


def test_t26_guards() -> None:
    assert which(row(), lt(fenced=True, starting=True), snap()) == ""
    assert which(row(), lt(fresh=True, fenced=True, starting=True, v=1), snap()) == ""
    assert which(row(), lt(fresh=True, fenced=True, starting=True), snap(jrn=replace(JRN, holder="peer"))) == ""


# ── несказанное ограждение ───────────────────────────────────────────────────
def test_t27_untold_start_fence_said_after_wait() -> None:
    r = row("fenced", lead(fenced=F_START), due=W_START)
    ev = lt(fenced=True, starting=True, yes=1)
    f = snap(jrn=replace(FJRN, fence=("start",)))
    assert which(r, ev, f) == "T27"
    nxt = fire(r, ev, f)
    assert said(nxt) == [FENCED_EVT]
    assert nxt.emits[0].fields == {"server": "alpha", "since": at(-30), "yes": 1, "voters": 3}
    assert got(nxt).fenced == replace(F_START, told=True) and nxt.row.state == "fenced"
    assert (nxt.role, nxt.row.due) == ("", None)
    assert which(nxt.row, ev, f) == ""


def test_t27_waits_its_time() -> None:
    f = snap(jrn=FJRN)
    early = row("fenced", lead(fenced=replace(F_START, since=at(-20))))
    assert which(early, lt(fenced=True, starting=True), f) == ""
    hopeful = lt(fenced=True, starting=True, hopeful=True)
    assert which(row("fenced", lead(fenced=F_START)), hopeful, f) == ""
    assert which(row("fenced", lead(fenced=replace(F_START, since=at(-300)))), hopeful, f) == "T27"
    assert which(row("fenced", lead(fenced=replace(F_START, hold=True, since=at(-900)))), hopeful, f) == ""


def test_t27_fence_after_epoch_return_waits_a_sound_return() -> None:
    """Цена ошибки: каждый возврат эпохи словом говорит «без кворума», хотя раньше срока возврата его и не бывает."""
    f = snap(jrn=FJRN)
    t = f.base.timing
    sound = t.yes_window_s + t.unfence_s
    assert sound > t.down_s
    back = Fenced(since=at(-sound), told=False, start=False, hold=False)
    assert which(row("fenced", lead(fenced=back)), lt(fenced=True), f) == "T27"
    assert which(row("fenced", lead(fenced=replace(back, since=at(1 - sound)))), lt(fenced=True), f) == ""


def test_t27_start_fence_of_machine_not_starting_is_not_said() -> None:
    r = row("fenced", lead(fenced=F_START))
    assert which(r, lt(fenced=True, starting=False), snap(jrn=FJRN)) == ""


def test_row_deadline_is_not_used() -> None:
    r = row("fenced", lead(fenced=F_START), due=W_START)
    assert which(r, Event("due", NOW), snap(jrn=FJRN)) == ""


# ── лишение и возврат ────────────────────────────────────────────────────────
@pytest.mark.parametrize("state", ["leading", "tie"])
def test_t28_fence_step_takes_write_right(state: str) -> None:
    ev = lt("fence", yes=1)
    assert which(row(state), ev, snap()) == "T28"
    nxt = fire(row(state), ev, snap())
    assert nxt.row.state == "fenced"
    assert got(nxt).fenced == Fenced(since=NOW, told=True, start=False, hold=False)
    assert (nxt.role, nxt.role_why) == ("fenced", "fence_quorum")
    assert said(nxt) == [FENCED_EVT]
    assert nxt.emits[0].fields == {"server": "alpha", "since": NOW, "yes": 1, "voters": 3}


def test_t28_one_voter_does_not_take_write_right() -> None:
    """Цена ошибки: сервер без шлюзов останавливается от молчания одного второго сервера."""
    assert which(row(), lt("fence", yes=0, v=1), snap()) == ""
    assert which(row(), lt("fence", yes=0, v=2), snap()) == "T28"


def test_t28_hold_step_does_nothing() -> None:
    assert which(row(), lt("hold", yes=0), snap()) == ""
    assert which(row(), lt("unfence"), snap()) == ""


def test_t28_guards() -> None:
    assert which(row("leading", lead(adopted=Adopted(7, NOW, "b"))), lt("fence"), snap()) == ""
    assert which(row(), lt("fence"), snap(jrn=replace(JRN, holder="peer"))) == ""


def test_t29a_told_episode_returns_with_event() -> None:
    r = row("fenced", lead(fenced=F_TOLD))
    ev = lt("unfence", fenced=True, yes=2)
    assert which(r, ev, snap(jrn=FJRN)) == "T29a"
    nxt = fire(r, ev, snap(jrn=FJRN))
    assert nxt.row.state == "leading" and got(nxt).fenced is None
    assert (nxt.role, nxt.role_why) == ("holder", "unfence_quorum")
    assert said(nxt) == [UNFENCED_EVT] and nxt.emits[0].fields == {"server": "alpha", "yes": 2, "voters": 3}


def test_t29a_told_start_fence_names_start() -> None:
    nxt = fire(row("fenced", lead(fenced=replace(F_START, told=True))), lt("unfence", fenced=True), snap(jrn=FJRN))
    assert (nxt.role, nxt.role_why) == ("holder", "unfence_start") and said(nxt) == [UNFENCED_EVT]


def test_t29b_untold_episode_returns_silently() -> None:
    r = row("fenced", lead(fenced=F_START), due=W_START)
    assert which(r, lt("unfence", fenced=True), snap(jrn=FJRN)) == "T29b"
    nxt = fire(r, lt("unfence", fenced=True), snap(jrn=FJRN))
    assert (nxt.row.state, nxt.role, nxt.role_why, nxt.emits) == ("leading", "holder", "unfence_start", ())
    assert got(nxt).fenced is None and nxt.row.due is None


def test_t29_waiting_for_members_is_not_returned() -> None:
    r = row("fenced", lead(fenced=replace(F_START, hold=True)))
    assert which(r, lt("unfence", fenced=True), snap(jrn=FJRN)) == ""


def test_t33_guest_with_foreign_hook_gets_no_write_right() -> None:
    f = snap(guest=True, hook_foreign=True, jrn=FJRN)
    for fenced in (F_TOLD, F_START):
        assert which(row("fenced", lead(fenced=fenced)), lt("unfence", fenced=True), f) == ""
    r = row("fenced", lead(fenced=F_TOLD))
    assert which(r, lt("unfence", fenced=True), snap(guest=True, jrn=FJRN)) == "T29a"
    assert which(r, lt("unfence", fenced=True), snap(hook_foreign=True, jrn=FJRN)) == "T29a"


def test_t33_does_not_shadow_later_rows_of_the_tick() -> None:
    f = snap(guest=True, hook_foreign=True, jrn=FJRN)
    r = row("fenced", lead(fenced=F_TOLD, tie=TieMark(since=at(-100), told=False)))
    assert which(r, lt("unfence", fenced=True, tie=True), f) == "T46"


# ── кворум выключен, а ограждение стоит ──────────────────────────────────────
def test_t23_rule_not_in_force_unfences_silently() -> None:
    r = row("fenced", lead(fenced=F_TOLD))
    f = snap(leader=False, jrn=FJRN)
    assert which(r, lt("hold", fenced=True), f) == "T23"
    nxt = fire(r, lt("hold", fenced=True), f)
    assert (nxt.row.state, nxt.role, nxt.role_why, nxt.emits) == ("leading", "holder", "unfence_quorum", ())
    assert got(nxt).fenced is None
    assert which(r, qt("wanted"), f) == "T23w"
    assert which(r, lt("hold", fenced=True, v=1), snap(jrn=FJRN)) == "T23"
    assert which(r, lt("hold", fenced=True), snap(jrn=FJRN, off=(off(OTHER_OFF),))) == "T23"


@pytest.mark.parametrize("kw", [{"off": (off("keys"),)}, {"off": (off("keys"), off("not_acked"))}, {"out": "away"},
                                {"busy": True}, {"waiting": True}])
def test_t24_fence_holds(kw: dict[str, Any]) -> None:
    r = row("fenced", lead(fenced=F_TOLD))
    f = snap(leader=False, jrn=FJRN, **kw)
    assert which(r, lt("hold", fenced=True), f) == ""
    assert which(r, qt("wanted"), f) == ""


def test_t23_in_force_and_under_adopted_epoch_no_rule() -> None:
    assert which(row("fenced", lead(fenced=F_TOLD)), lt("hold", fenced=True), snap(jrn=FJRN)) == ""
    r = row("fenced", lead(fenced=F_TOLD, adopted=Adopted(7, NOW, "b"), adopt_told=7))
    assert which(r, lt("hold", fenced=True), snap(leader=False, jrn=FJRN)) == ""


def test_t23_guest_with_foreign_hook_keeps_journal() -> None:
    nxt = fire(row("fenced", lead(fenced=F_TOLD)), lt("hold", fenced=True),
               snap(leader=False, guest=True, hook_foreign=True, jrn=FJRN))
    assert (nxt.role, nxt.row.state) == ("", "leading") and got(nxt).fenced is None


def test_t17_journal_with_write_right_closes_episode() -> None:
    r = row("fenced", lead(fenced=F_TOLD))
    assert which(r, lt("hold"), snap()) == "T17"
    nxt = fire(r, lt("hold"), snap())
    assert (nxt.row.state, nxt.role, nxt.emits) == ("leading", "", ()) and got(nxt).fenced is None
    assert which(row("fenced", lead(fenced=replace(F_START, told=True))), lt("hold"), snap()) == ""
    assert which(r, lt("hold"), snap(jrn=FJRN)) == ""


# ── гость ────────────────────────────────────────────────────────────────────
def test_t20_first_majority_under_epoch_by_decision() -> None:
    f = snap(guest=True)
    assert which(row(), lt(yes=2), f) == "T20"
    nxt = fire(row(), lt(yes=2), f)
    assert got(nxt).armed == Armed(e=5, at=NOW) and nxt.role == ""
    assert which(row(), lt(yes=1), f) == ""
    assert which(row(), lt(yes=2, v=4), f) == "T20"
    assert which(row(), lt(yes=3, fenced=True), f) == ""
    assert which(nxt.row, lt(yes=3), f) == ""
    assert which(row(), lt(yes=3), snap()) == ""
    assert which(row(), lt(yes=3), snap(guest=True, jrn=replace(JRN, holder="peer"))) == ""


def test_t13_new_epoch_by_decision_starts_anew() -> None:
    r = row("leading", lead(armed=Armed(e=4, at=at(-600))))
    assert which(r, lt(yes=1), snap(guest=True)) == "T13"
    assert got(fire(r, lt(yes=1), snap(guest=True))).armed is None
    assert which(r, lt(yes=2), snap(guest=True)) == "T20"
    assert which(row("leading", lead(armed=Armed(e=5, at=NOW))), lt(yes=1), snap(guest=True)) == ""


def test_t35_guest_waits_for_members_fenced() -> None:
    r = row("off", LeadData())
    f = snap(guest=True, waiting=True, paired=False, jrn=replace(JRN, epoch=0))
    assert which(r, GUEST_START, f) == "T35"
    nxt = fire(r, GUEST_START, f)
    assert nxt.row.state == "fenced" and got(nxt).fenced == Fenced(since=NOW, told=False, start=True, hold=True)
    assert (nxt.role, nxt.role_why, nxt.row.due) == ("fenced", "fence_start", None)
    assert which(nxt.row, GUEST_START, f) == ""


def test_t35_guards() -> None:
    r = row("off", LeadData())
    assert which(r, GUEST_START, snap(guest=True, waiting=True)) == ""         # эпоха по решению: без голосов
    assert which(r, GUEST_START, snap(guest=True, waiting=True, hook_foreign=True)) == "T35"
    assert which(r, GUEST_START, snap(guest=True, jrn=replace(JRN, epoch=0))) == ""
    assert which(r, GUEST_START, snap(waiting=True, jrn=replace(JRN, epoch=0))) == ""
    assert which(r, GUEST_START, snap(guest=True, waiting=True, jrn=replace(JRN, epoch=0, holder="peer"))) == ""


def test_t36_members_arrived_fence_becomes_start() -> None:
    r = row("fenced", LeadData(fenced=Fenced(since=at(-50), told=False, start=True, hold=True)))
    ev = Event("word:quorum_guest", GuestMembers("a", ("a", "b", "a1"), None, 8789))
    f = snap(guest=True, jrn=FJRN)
    assert which(r, ev, f) == "T36"
    nxt = fire(r, ev, f)
    assert got(nxt).fenced == Fenced(since=at(-50), told=False, start=True, hold=False)
    assert (nxt.row.state, nxt.role, nxt.row.due) == ("fenced", "", None)
    assert which(r, Event("word:quorum_guest", GuestMembers(None, ("a", "b", "a1"), None, 0)), f) == ""
    assert which(r, Event("word:quorum_guest", GuestMembers("a", (), None, 8789)), f) == ""
    assert which(nxt.row, ev, f) == ""


# ── пары нет ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(("ev", "rule"), [(START, "T51a"), (qt("unfence_unpaired"), "T51b")])
def test_t51_no_pair_no_fence(ev: Event, rule: str) -> None:
    r = row("fenced", LeadData(fenced=F_TOLD))
    assert which(r, ev, snap(**ORPHAN, jrn=FJRN)) == rule
    nxt = fire(r, ev, snap(**ORPHAN, jrn=FJRN))
    assert (nxt.row.state, nxt.role, nxt.role_why, nxt.emits) == ("off", "holder", "unfence_unpaired", ())
    assert got(nxt).fenced is None
    assert which(row("off", LeadData()), ev, snap(**ORPHAN, jrn=FJRN)) == rule  # ограждение только в журнале
    assert which(r, ev, snap(**ORPHAN)) == rule                                 # и только в строке
    assert which(row("off", LeadData()), ev, snap(**ORPHAN)) == ""
    assert which(r, ev, snap(**ORPHAN, jrn=FJRN, guest=True)) == ""
    assert which(row("off", LeadData()), ev, snap(**ORPHAN, jrn=replace(FJRN, fence=("hook",)))) == ""


def test_t51b_other_step_is_not_it() -> None:
    assert which(row("fenced", LeadData(fenced=F_TOLD)), qt("qmem"), snap(**ORPHAN, jrn=FJRN)) == ""


@pytest.mark.parametrize("state", LEAD_STATES)
def test_unpair_from_every_state_gives_initial_row(state: str) -> None:
    fenced = state == "fenced"
    d = lead(fenced=F_START if fenced else None, adopted=Adopted(7, NOW, "b"), granted=3,
             tie=TieMark(NOW, state == "tie"), armed=Armed(5, NOW), qmem_at=NOW)
    r = row(state, d, due=W_BACK if fenced else None)
    f = snap(jrn=FJRN if fenced else JRN)
    assert which(r, Event("unpair"), f) == "T50"
    nxt = fire(r, Event("unpair"), f)
    assert (nxt.row.state, nxt.row.data, nxt.row.due, nxt.emits) == ("off", LeadData(), None, ())
    assert (nxt.role, nxt.role_why) == (("holder", "unfence_unpaired") if fenced else ("", ""))
    assert fire(r, Event("unpair"), snap(jrn=FJRN, guest=True)).role == ""      # журнал гостя снимает не кворум


# ── ничья ────────────────────────────────────────────────────────────────────
def test_t46_tie_said_after_its_time() -> None:
    assert which(row(), lt(tie=True, yes=2, v=4), snap()) == "T46s"
    opened = fire(row(), lt(tie=True, yes=2, v=4), snap())
    assert got(opened).tie == TieMark(since=NOW, told=False) and opened.row.state == "leading" and not opened.emits
    tied = lt(tie=True, yes=2, v=4, see=("a1", "a2"), no=("b", "a3"), info=ProbeInfo(hs=4, flow=False, at=at(80)))
    assert which(opened.row, tied, snap(now=at(89))) == ""
    assert which(opened.row, tied, snap(now=at(90))) == "T46"
    nxt = fire(opened.row, tied, snap(now=at(90)))
    assert nxt.row.state == "tie" and nxt.role == ""
    assert got(nxt).tie == TieMark(since=NOW, told=True, yes=2, v=4)
    assert said(nxt) == [("evt_reserveQuorum_tie", "leader")]
    assert nxt.emits[0].fields == {"me": "alpha", "since": NOW, "see": ["a1", "a2"], "no": ["b", "a3"],
                                   "online": 4, "flow": False, "info_at": at(80)}
    bare = fire(opened.row, lt(tie=True, yes=1, v=2), snap(now=at(90)))
    assert bare.emits[0].fields == {"me": "alpha", "since": NOW, "see": [], "no": []}
    named = fire(opened.row, lt(tie=True, yes=1, v=2), snap(now=at(90), peer="beta"))
    assert named.emits[0].fields["peer"] == "beta", "до первого `st` второй стороны имя — по строке пары"


def test_t46_untold_tie_that_passed_is_forgotten() -> None:
    r = row("leading", lead(tie=TieMark(since=at(-30), told=False)))
    assert which(r, lt(), snap()) == "T46x"
    assert got(fire(r, lt(), snap())).tie is None


def test_t47_told_tie_is_not_repeated_after_restart() -> None:
    r = row("tie", lead(tie=TieMark(since=at(-900), told=True, yes=2, v=4)))
    assert which(r, lt(tie=True, yes=2, v=4), snap()) == ""


def test_t48_tie_over_after_clear_time() -> None:
    r = row("tie", lead(tie=TieMark(since=at(-900), told=True, yes=3, v=3)))
    assert which(r, lt(), snap()) == "T48g"
    gone = fire(r, lt(), snap())
    assert got(gone).tie == TieMark(since=at(-900), told=True, over=NOW, yes=3, v=3) and not gone.emits
    assert gone.row.state == "tie"
    assert which(gone.row, lt(), snap(now=at(59))) == ""
    assert which(gone.row, lt(tie=True), snap(now=at(30))) == "T46r"
    assert got(fire(gone.row, lt(tie=True), snap(now=at(30)))).tie == TieMark(since=at(-900), told=True, yes=3, v=3)
    assert which(gone.row, lt(), snap(now=at(60))) == "T48"
    nxt = fire(gone.row, lt(yes=3), snap(now=at(60)))
    assert nxt.row.state == "leading"
    assert got(nxt).tie == TieMark(since=at(-900), told=False, over=NOW, yes=3, v=3)
    assert said(nxt) == [("evt_reserveQuorum_tie_over", "stayed")]
    assert nxt.emits[0].fields == {"server": "alpha", "mine": True, "yes": 3, "voters": 3}
    assert which(nxt.row, lt(), snap(now=at(120))) == ""
    assert which(nxt.row, lt(tie=True), snap(now=at(120))) == "T46s"


def test_t48_fenced_variant() -> None:
    r = row("fenced", lead(fenced=F_TOLD, tie=TieMark(since=at(-900), told=True, over=at(-60))))
    assert which(r, lt(fenced=True, yes=1), snap(jrn=FJRN)) == "T48"
    nxt = fire(r, lt(fenced=True, yes=1), snap(jrn=FJRN))
    assert said(nxt) == [("evt_reserveQuorum_tie_over", "fenced")] and nxt.row.state == "fenced"


def test_t49_tie_ended_by_move() -> None:
    r = row("tie", lead(tie=TieMark(since=at(-900), told=True, yes=1, v=4)))
    f = snap(out="away", q2=True)
    assert which(r, lt(yes=3, v=3), f) == "T49"
    nxt = fire(r, lt(yes=3, v=3), f)
    assert nxt.row.state == "leading"
    assert got(nxt).tie == TieMark(since=at(-900), told=False, over=NOW, yes=1, v=4)
    assert said(nxt) == [("evt_reserveQuorum_tie_over", "moved")]
    assert nxt.emits[0].fields == {"server": "alpha", "mine": True, "yes": 1, "voters": 4}  # счёт — дома
    silent = fire(row("tie", lead(tie=TieMark(since=at(-900), told=True))), lt(), f)
    assert not silent.emits and got(silent).tie == TieMark(since=at(-900), told=False, over=NOW)
    untold = row("leading", lead(tie=TieMark(since=at(-30), told=False)))
    assert which(untold, lt(), f) == "T46x"
    assert which(r, lt(), snap(out="handing")) == "T48g"


def test_t46c_count_of_told_tie_follows_home_ticks() -> None:
    r = row("tie", lead(tie=TieMark(since=at(-900), told=True, yes=2, v=4)))
    assert which(r, lt(tie=True, yes=2, v=4), snap()) == ""
    assert which(r, lt(yes=1, v=4), snap()) == "T48g"                            # прежде счёта — отметка «ничьей нет»
    gone = fire(r, lt(yes=1, v=4), snap())
    assert which(gone.row, lt(yes=1, v=4), snap(now=at(5))) == "T46c"
    nxt = fire(gone.row, lt(yes=1, v=4), snap(now=at(5)))
    assert got(nxt).tie == TieMark(since=at(-900), told=True, over=NOW, yes=1, v=4) and not nxt.emits
    assert nxt.row.state == "tie" and which(nxt.row, lt(yes=1, v=4), snap(now=at(10))) == ""
    untold = row("leading", lead(tie=TieMark(since=at(-30), told=False)))
    assert which(untold, lt(tie=True, yes=2, v=4), snap()) == ""
    assert which(r, lt(tie=True, yes=1, v=2), snap(q2=True)) == ""                # счёт машины отъезда — не тот
    assert which(r, lt(tie=True, yes=1, v=2), snap(out="handing")) == ""          # и в ходе передачи


def test_state_follows_data() -> None:
    fenced_tie = row("fenced", lead(fenced=F_TOLD, tie=TieMark(since=at(-100), told=False)))
    said_fenced = fire(fenced_tie, lt(tie=True, fenced=True, yes=2, v=4), snap(jrn=FJRN))
    assert said_fenced.row.state == "fenced" and got(said_fenced).tie == TieMark(at(-100), True, yes=2, v=4)
    back = fire(said_fenced.row, lt("unfence", fenced=True, tie=True, yes=2, v=4), snap(jrn=FJRN))
    assert (back.row.state, back.role) == ("tie", "holder")                      # ограждение снято — ничья сказана
    lost = fire(row("tie", lead(tie=TieMark(NOW, True, yes=2, v=4))), lt("fence", yes=1, v=4), snap())
    assert lost.row.state == "fenced"
