"""Автомат `quorum_cand`: ничья о линии второй стороны — объявление по сроку, срок отбоя, отбой «остались» и
«переехали», счёт сказанной ничьей, выбор справки о трафике. Свой взгляд здесь — «вижу»: тихое окно кода не
открывается (оно — в `test_tie_window.py`)."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, get_args, get_type_hints

import pytest

from awgbot.agent.quorum.model import Confirm, Tally, Timing
from awgbot.agent.reserve.fsm.views import CandView, InView
from awgbot.agent.reserve.quorum import cand_tie as ti
from awgbot.agent.reserve.quorum import cand_win as w
from awgbot.agent.reserve.quorum.cand_model import CandData, CandTie, CodeWin
from awgbot.agent.reserve.quorum.cand_table import TABLE
from awgbot.agent.reserve.quorum.cand_take import HOSTED
from awgbot.agent.wire.quorum.probe import ProbeInfo
from awgbot.agent.wire.quorum.words import QMem
from tests5.reserve.qcand._make import (FORM, NODES, NOW, SPLIT, TC, WP, Rig, at, calm, ct, fire, got, inn, make, qt,
                                        row, snap, tied, which)

TIE_S = Timing().tie_s
CLEAR_S = Timing().tie_clear_s
IN_STATES = get_args(get_type_hints(InView)["state"])
BUSY = [s for s in IN_STATES if s not in w.ZONE_FREE]
EARLY = [s for s in IN_STATES if s not in HOSTED]
TIE_ROWS = ("T24", "T24a", "T25g", "T25", "T25w", "T26")
BOTH = Tally(("a1", "a2"), (), ("b",))
TOLD = CandTie(since=NOW, told=True, over=None, y=1, v=3)
SEES: dict[str, Any] = {"own": "see"}
PLAIN = {"peer": "Beta", "since": NOW, "see": ["a1"], "no": ["a2"], "peer_told": True}
INFO = ProbeInfo(hs=1, flow=True, at=at(5))
LATER = ProbeInfo(hs=2, flow=False, at=at(9))
TWIN = ProbeInfo(hs=7, flow=False, at=at(5))
BLANK = ProbeInfo(hs=3, flow=True, at="")


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    r = make(tmp_path)
    r.fact(st_g=1, own="see")
    assert r.send(WP, QMem("a", 1, FORM.members)) == "T01"
    return r


def mark(**kw: Any) -> CandData:
    return CandData(peer=FORM, tie=replace(TOLD, **kw))


def told(rig: Rig) -> Rig:
    """Ничья сказана ровно в срок: момент — `at(TIE_S)`."""
    rig.shift(TIE_S)
    assert rig.tied() == "T24"
    return rig


def gone(rig: Rig) -> Rig:
    """Сказанной ничьей нет: срок отбоя — от `at(TIE_S)`."""
    told(rig)
    assert rig.calm() == "T25g"
    return rig


def over(rig: Rig) -> Rig:
    gone(rig)
    rig.shift(CLEAR_S)
    assert rig.calm() == "T25"
    return rig


def variants(rig: Rig) -> list[str]:
    return [e.variant for e in rig.told(ti.TIE_OVER)]


# ── объявление ───────────────────────────────────────────────────────────────
def test_tie_told_at_term(rig: Rig) -> None:
    rig.shift(5 + TIE_S - 1)
    assert rig.tied(at(5)) == "" and rig.data().tie is None and rig.state() == "quiet"
    rig.shift(1)
    assert rig.tied(at(5)) == "T24"
    assert rig.data().tie == CandTie(since=at(5), told=True, over=None, y=1, v=3)
    assert rig.state() == "tie" and rig.effects() == [] and rig.data().code == CodeWin(open=False)
    (said,) = rig.told(ti.TIE)
    assert (said.variant, dict(said.fields)) == ("candidate", {**PLAIN, "since": at(5)})
    assert rig.engine.view(CandView).tie_since == at(5) and rig.told(w.CODE_NEEDED) == []


def test_tie_needs_since(rig: Rig) -> None:
    rig.shift(TIE_S * 3)
    assert rig.tied(None) == "" and rig.data().tie is None and rig.told(ti.TIE) == []
    assert which(row(), tied(None), snap(now=at(TIE_S * 3), **SEES)) == ""
    assert which(row(), tied(), snap(now=at(TIE_S * 3), **SEES)) == "T24"


@pytest.mark.parametrize("state", BUSY)
def test_tie_waits_while_zone_busy(rig: Rig, state: str) -> None:
    rig.fact(inn=inn(state))
    rig.shift(TIE_S)
    assert rig.tied() == "" and rig.data().tie is None and rig.told(ti.TIE) == []
    assert which(row(), tied(), snap(now=at(TIE_S), inn=inn(state), **SEES)) == ""


def test_tie_told_when_relaying(rig: Rig) -> None:
    assert {"opening", "serving", "releasing"} <= set(BUSY) and not {"idle", "relaying"} & set(BUSY)
    rig.fact(inn=inn("relaying"))
    told(rig)
    assert rig.data().tie == TOLD and len(rig.told(ti.TIE)) == 1


def terms(timing: Timing | None, tie_s: int, clear_s: int) -> None:
    assert which(row(), tied(), snap(now=at(tie_s - 1), timing=timing, **SEES)) == ""
    assert which(row(), tied(), snap(now=at(tie_s), timing=timing, **SEES)) == "T24"
    waiting = row(mark(over=NOW), "tie")
    assert which(waiting, calm(), snap(now=at(clear_s - 1), timing=timing, **SEES)) == ""
    assert which(waiting, calm(), snap(now=at(clear_s), timing=timing, **SEES)) == "T25"


def test_tie_default_timing() -> None:
    terms(None, TIE_S, CLEAR_S)


def test_tie_uses_peer_timing() -> None:
    terms(replace(Timing(), tie_s=20, tie_clear_s=7), 20, 7)
    terms(replace(Timing(), tie_s=200, tie_clear_s=130), 200, 130)


def test_tie_info_fields(rig: Rig) -> None:
    rig.shift(TIE_S)
    assert rig.tied(info=ProbeInfo(hs=0, flow=False, at=at(3)), info_by="a1") == "T24"
    (said,) = rig.told(ti.TIE)
    assert dict(said.fields) == {**PLAIN, "online": 0, "flow": False, "info_at": at(3), "info_by": "a1"}
    assert type(said.fields["online"]) is int and said.fields["flow"] is False
    nameless = fire(row(), tied(info=INFO), snap(now=at(TIE_S), **SEES))    # чья справка — не названо: поля нет
    assert dict(nameless.emits[0].fields) == {**PLAIN, "online": 1, "flow": True, "info_at": at(5)}
    assert nameless.emits[0].fields["flow"] is True


def test_tie_without_info_no_fields(rig: Rig) -> None:
    told(rig)
    assert dict(rig.told(ti.TIE)[0].fields) == PLAIN
    orphan = fire(row(), tied(info_by="a1"), snap(now=at(TIE_S), **SEES))   # узел назван, а справки нет
    assert dict(orphan.emits[0].fields) == PLAIN


@pytest.mark.parametrize("facts, reached", [({"peer_admin": False}, False), ({"same_admin": True}, False),
                                            ({"peer_admin_open": False}, False), ({}, True)])
def test_tie_peer_told(rig: Rig, facts: dict[str, Any], reached: bool) -> None:
    rig.fact(**facts)
    told(rig)
    (said,) = rig.told(ti.TIE)
    assert said.fields["peer_told"] is reached and said.variant == "candidate"


def test_tie_not_repeated_while_told(rig: Rig) -> None:
    told(rig)
    for step in (1, TIE_S, TIE_S * 5):
        rig.shift(step)
        assert rig.tied() == ""
    assert len(rig.told(ti.TIE)) == 1 and rig.rules() == ["T01", "T24"] and rig.data().tie == TOLD


def test_tie_not_repeated_after_restart(rig: Rig) -> None:
    told(rig).restart()
    rig.shift(TIE_S * 2)
    assert rig.tied() == "" and rig.tied() == ""
    assert len(rig.told(ti.TIE)) == 1 and rig.rules() == ["T01", "T24"]
    assert rig.engine.view(CandView).tie_since == NOW and rig.state() == "tie" and rig.data().tie == TOLD


# ── срок отбоя ───────────────────────────────────────────────────────────────
def test_tie_gone_starts_clear(rig: Rig) -> None:
    told(rig)
    rig.shift(10)
    assert rig.calm() == "T25g"
    assert rig.data().tie == replace(TOLD, over=at(TIE_S + 10)) and rig.state() == "tie"
    assert rig.told(ti.TIE_OVER) == [] and len(rig.told(ti.TIE)) == 1


def test_tie_gone_mark_not_moved_by_next_ticks(rig: Rig) -> None:
    gone(rig)
    for _ in range(3):
        rig.shift(7)
        assert rig.calm() == ""
    assert rig.data().tie == replace(TOLD, over=at(TIE_S))


def test_tie_back_within_clear_same_announcement(rig: Rig) -> None:
    gone(rig)
    rig.shift(CLEAR_S - 1)
    assert rig.tied() == "T24a" and rig.data().tie == TOLD and rig.state() == "tie"
    rig.shift(CLEAR_S * 3)
    assert rig.tied() == "" and rig.told(ti.TIE_OVER) == []        # ничья длится — срок отбоя не идёт
    assert rig.calm() == "T25g" and rig.data().tie == replace(TOLD, over=at(TIE_S + CLEAR_S * 4 - 1))
    rig.shift(CLEAR_S - 1)
    assert rig.calm() == ""
    rig.shift(1)
    assert rig.calm() == "T25"
    assert len(rig.told(ti.TIE)) == 1 and variants(rig) == ["stayed"]


def test_tie_over_at_clear_term(rig: Rig) -> None:
    gone(rig)
    rig.shift(CLEAR_S - 1)
    assert rig.calm() == "" and rig.told(ti.TIE_OVER) == []
    rig.shift(1)
    rig.fact(v=4)
    assert rig.calm(tally=BOTH) == "T25"
    (said,) = rig.told(ti.TIE_OVER)
    assert (said.variant, dict(said.fields)) == ("stayed", {"server": "Beta", "yes": 2, "voters": 4})
    assert rig.data().tie == CandTie(since=NOW, told=False, over=at(TIE_S + CLEAR_S), y=2, v=4)
    assert rig.state() == "quiet" and rig.effects() == [] and rig.engine.view(CandView).tie_since is None
    assert rig.calm() == "" and rig.tied(at(TIE_S + CLEAR_S)) == ""     # счёт закрытой отметки больше не ведётся
    assert rig.data().tie == CandTie(since=NOW, told=False, over=at(TIE_S + CLEAR_S), y=2, v=4)


@pytest.mark.parametrize("state", BUSY)
def test_tie_over_waits_while_zone_busy(rig: Rig, state: str) -> None:
    gone(rig)
    rig.fact(inn=inn(state))
    rig.shift(CLEAR_S * 2)
    assert rig.calm() == "" and rig.told(ti.TIE_OVER) == []
    assert rig.data().tie == replace(TOLD, over=at(TIE_S)) and rig.state() == "tie"


def test_tie_over_after_failed_take(rig: Rig) -> None:
    gone(rig)
    rig.fact(inn=inn("opening"))
    rig.shift(CLEAR_S * 2)
    assert rig.calm() == ""
    rig.fact(inn=inn())
    assert rig.calm() == "T25" and variants(rig) == ["stayed"]
    assert rig.data().tie == replace(TOLD, told=False, over=at(TIE_S + CLEAR_S * 2))


def test_tie_new_episode_after_over(rig: Rig) -> None:
    over(rig)
    again = at(TIE_S + CLEAR_S + 10)
    rig.shift(10 + TIE_S - 1)
    assert rig.tied(again) == "" and rig.data().tie == replace(TOLD, told=False, over=at(TIE_S + CLEAR_S))
    rig.shift(1)
    assert rig.tied(again) == "T24"
    assert [e.fields["since"] for e in rig.told(ti.TIE)] == [NOW, again]
    assert rig.data().tie == replace(TOLD, since=again) and rig.state() == "tie"


# ── счёт ─────────────────────────────────────────────────────────────────────
def test_tie_count_remembered(rig: Rig) -> None:
    told(rig)
    assert rig.tied() == ""
    assert rig.tied(tally=BOTH) == "T26" and rig.data().tie == replace(TOLD, y=2)
    assert rig.tied(tally=BOTH) == ""
    rig.fact(v=4)
    assert rig.tied(tally=BOTH) == "T26" and rig.data().tie == replace(TOLD, y=2, v=4)
    rig.fact(inn=inn("opening"))
    assert rig.tied() == "" and rig.data().tie == replace(TOLD, y=2, v=4)
    rig.fact(inn=inn("relaying"))
    assert rig.tied() == "T26" and rig.data().tie == replace(TOLD, y=1, v=4)
    assert rig.told(ti.TIE_OVER) == [] and len(rig.told(ti.TIE)) == 1 and rig.state() == "tie"


def test_tie_count_is_last_row(rig: Rig) -> None:
    told(rig)
    assert rig.calm(tally=BOTH) == "T25g" and rig.data().tie == replace(TOLD, over=at(TIE_S))
    assert rig.calm(tally=BOTH) == "T26" and rig.data().tie == replace(TOLD, over=at(TIE_S), y=2)


# ── приём состоялся ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("state", HOSTED)
def test_tie_moved_on_hosting(rig: Rig, state: str) -> None:
    told(rig)
    rig.shift(30)
    rig.fact(inn=inn(state), v=5)
    assert rig.refresh() == "T27"
    (said,) = rig.told(ti.TIE_OVER)
    assert (said.variant, dict(said.fields)) == ("moved", {"server": "Beta", "yes": 1, "voters": 3})
    assert rig.data().tie == replace(TOLD, told=False, over=at(TIE_S + 30)) and rig.state() == "quiet"
    assert rig.refresh() == "" and rig.calm() == "" and variants(rig) == ["moved"]


@pytest.mark.parametrize("state", EARLY)
def test_tie_moved_not_before_hosted(state: str) -> None:
    waiting = row(mark(), "tie")
    assert not ti.g_moved(waiting, qt(), snap(inn=inn(state)))
    assert which(waiting, qt(), snap(inn=inn(state))) != "T27"
    assert which(waiting, qt(), snap(inn=inn("serving"))) == "T27"
    assert not ti.g_moved(waiting, qt("code_link_watch"), snap(inn=inn("serving")))
    assert not ti.g_moved(waiting, calm(), snap(inn=inn("serving")))


def test_tie_moved_untold_no_transition(rig: Rig) -> None:
    for tie in (None, replace(TOLD, told=False, over=NOW)):
        assert which(row(CandData(peer=FORM, tie=tie)), qt(), snap(inn=inn("serving"))) == ""
    rig.fact(inn=inn("serving"))
    assert rig.refresh() == "" and rig.told(ti.TIE_OVER) == []


@pytest.mark.parametrize("count", [{"y": None, "v": None}, {"y": None}, {"v": None}])
def test_tie_moved_without_count_closes_silently(count: dict[str, Any]) -> None:
    nxt = fire(row(mark(**count), "tie"), qt(), snap(now=at(9), inn=inn("serving")))
    assert list(nxt.emits) == [] and nxt.row.state == "quiet"
    assert got(nxt).tie == replace(TOLD, told=False, over=at(9), **count)


def test_tie_moved_after_code_window_row(rig: Rig) -> None:
    rig.fact(own="uns")
    told(rig)
    assert rig.data().code.open and rig.state() == "code"
    rig.fact(inn=inn("serving"))
    assert rig.refresh() == "W35" and rig.told(ti.TIE_OVER) == [] and not rig.data().code.open
    assert rig.refresh() == "T27" and variants(rig) == ["moved"]
    assert rig.state() == "quiet" and rig.data().code.closed == "taken"


# ── чего строки ничьей не делают ─────────────────────────────────────────────
def test_two_silent_is_no_tie(rig: Rig) -> None:
    lone = Tally(("a1",), ("a2",), ("b", "a3"))
    rig.fact(v=4)
    rig.shift(TIE_S * 2)
    assert rig.tick(None, tally=lone) == "" and rig.tick(None, tally=lone, tie_since=NOW) == ""
    assert rig.data().tie is None and rig.rules() == ["T01"] and rig.told(ti.TIE) == []
    assert which(row(), ct(None, tally=lone, tie_since=NOW), snap(now=at(TIE_S * 2), v=4)) == ""


def test_unpair_drops_tie_silently(rig: Rig) -> None:
    told(rig)
    assert rig.send("unpair") == "T50"
    assert rig.data() == CandData() and rig.state() == "off" and rig.told(ti.TIE_OVER) == []
    rig.shift(CLEAR_S)
    assert rig.calm() == "" and rig.refresh() == "" and rig.told(ti.TIE_OVER) == []


def test_tie_rows_only_on_settle(rig: Rig) -> None:
    rows = [t for t in TABLE if t.id.rsplit(".", 1)[-1] in TIE_ROWS]
    assert [t.event for t in rows] == [TC] * len(TIE_ROWS)
    window = CodeWin(open=True, since=NOW, episode=NOW, by="tie")
    cases = [(CandData(peer=FORM), True), (mark(over=NOW), True), (mark(), False), (mark(over=NOW), False),
             (CandData(peer=FORM, code=window), False), (mark(y=0), True)]
    f = snap(now=at(TIE_S), **SEES)
    for n, (d, tie) in enumerate(cases):
        body: dict[str, Any] = {"tally": SPLIT, "tie": tie, "tie_since": NOW if tie else None}
        fits = [t.id.rsplit(".", 1)[-1] for t in rows if t.guard(row(d), ct(None, **body), f)]
        assert fits[:1] == [TIE_ROWS[n]]                            # сверка без шага — строка есть
        assert not any(t.guard(row(d), ct(Confirm(NODES, n=7), **body), f) for t in rows)
        assert not any(t.guard(row(d), qt(), f) for t in rows)
    rig.shift(TIE_S)
    assert rig.tick(Confirm(NODES, n=7), tally=SPLIT, tie=True, tie_since=NOW) not in TIE_ROWS
    assert rig.data().tie is None and rig.told(ti.TIE) == []


# ── выбор справки ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("yes, infos, want", [
    (("a1", "a2"), {"a1": INFO, "a2": LATER}, (LATER, "a2")),      # поздняя из двух
    (("a2", "a1"), {"a2": LATER, "a1": INFO}, (LATER, "a2")),
    (("a1",), {"a1": INFO, "a2": LATER}, (INFO, "a1")),            # узел вне `yes` не идёт
    (("a1", "a2"), {"a2": LATER}, (LATER, "a2")),                  # узел без справки
    (("a1", "a2"), {"a1": INFO, "a2": BLANK}, (INFO, "a1")),       # справка без момента снятия
    (("a2", "a1"), {"a2": BLANK}, (None, None)),
    (("a1", "a2"), {"a1": INFO, "a2": TWIN}, (INFO, "a1")),        # равные — первый по порядку `yes`
    (("a2", "a1"), {"a1": INFO, "a2": TWIN}, (TWIN, "a2")),
    (("a1", "a2"), {}, (None, None)),
    ((), {"a1": INFO}, (None, None)),
])
def test_best_info(yes: tuple[str, ...], infos: dict[str, ProbeInfo], want: tuple[Any, Any]) -> None:
    assert ti.best(yes, infos) == want
