"""Автомат `quorum_cand`: тихое окно аварийного кода на время ничьей — открытие объявлением, закрытие отбоем, окно
ничьей без ничьей, соседство с окном по голосам и вводом кода. Свой взгляд здесь — «не вижу»."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from awgbot.agent.quorum.model import Tally, Timing
from awgbot.agent.reserve.quorum import cand_tie as ti
from awgbot.agent.reserve.quorum import cand_win as w
from awgbot.agent.reserve.quorum.cand_model import CODE_WINDOW_S, CandData, CandTie, CodeWin
from awgbot.agent.wire.quorum.words import QMem
from tests5.reserve.qcand._make import (FORM, NOW, WP, Rig, at, calm, ct, fire, got, make, row, snap, taken, tied,
                                        which)
from tests5.reserve.qcand.test_code_in import failed

TIE_S = Timing().tie_s
CLEAR_S = Timing().tie_clear_s
TOLD = CandTie(since=NOW, told=True, over=None, y=1, v=3)
WINDOW = CodeWin(open=True, since=at(TIE_S), episode=at(TIE_S), by="tie")
SAID = replace(WINDOW, told=True)                                   # в эпизоде окна уже говорилось
MUTE = Tally((), ("a2",), ("a1",))                                  # никто не видит, большинства «нет» нет
WAITING = replace(TOLD, over=NOW)


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    r = make(tmp_path)
    r.fact(st_g=1)
    assert r.send(WP, QMem("a", 1, FORM.members)) == "T01"
    return r


def quiet(rig: Rig) -> Rig:
    """Ничья сказана при своём «не вижу»: тихое окно открыто в момент `at(TIE_S)`."""
    rig.shift(TIE_S)
    assert rig.tied() == "T24" and rig.data().code == WINDOW
    return rig


def over(rig: Rig) -> Rig:
    quiet(rig)
    assert rig.calm() == "T25g"
    rig.shift(CLEAR_S)
    assert rig.calm() == "T25"
    return rig


# ── открытие ─────────────────────────────────────────────────────────────────
def test_tie_opens_quiet_window(rig: Rig) -> None:
    rig.shift(TIE_S - 1)
    assert rig.tied() == "" and not rig.data().code.open
    rig.shift(1)
    assert rig.tied() == "T24"
    assert rig.data().code == WINDOW and rig.data().tie == TOLD and rig.state() == "code"
    assert rig.told(w.CODE_NEEDED) == [] and len(rig.told(ti.TIE)) == 1 and rig.effects() == []
    late = at(CODE_WINDOW_S + 100)
    tries = CodeWin(open=False, tries=(at(100), at(101), at(2000)))
    nxt = fire(row(CandData(peer=FORM, code=tries)), tied(), snap(now=late))
    assert got(nxt).code == CodeWin(open=True, since=late, episode=late, by="tie", told=False, closed=None,
                                    closed_at=None, pending=False, tries=(at(101), at(2000)))
    assert [e.kind for e in nxt.emits] == [ti.TIE] and nxt.row.state == "code"


def test_tie_window_continues_prior_episode() -> None:
    prior = CodeWin(open=False, since=at(1), episode=at(1), by="quorum", told=True, closed="seen", closed_at=at(9))
    nxt = fire(row(CandData(peer=FORM, code=prior)), tied(), snap(now=at(TIE_S)))
    assert got(nxt).code == CodeWin(open=True, since=at(TIE_S), episode=at(1), by="tie", told=True)
    assert [e.kind for e in nxt.emits] == [ti.TIE]
    unsaid = fire(row(CandData(peer=FORM, code=replace(prior, told=False))), tied(), snap(now=at(TIE_S)))
    assert got(unsaid).code == CodeWin(open=True, since=at(TIE_S), episode=at(1), by="tie", told=False)
    # отметка «код введён» и «сказано» без эпизода в новое окно не идут
    odd = CodeWin(open=False, since=at(1), by="link", told=True, closed="used", closed_at=at(2), pending=True)
    assert ti.quiet_open(CandData(code=odd), at(7)) == CodeWin(open=True, since=at(7), episode=at(7), by="tie")


@pytest.mark.parametrize("block", ["not_ready", "no_data", "manual_dns"])
def test_tie_window_ignores_code_block(rig: Rig, block: str) -> None:
    rig.fact(code_block=block, code_box=False, pkg=False)
    quiet(rig)
    assert rig.state() == "code" and rig.told(w.CODE_NEEDED) == []


@pytest.mark.parametrize("facts, code, state", [
    ({"own": "see"}, CodeWin(open=False), "tie"),
    ({"own": "held"}, CodeWin(open=False), "tie"),
    ({"own": "sus"}, CodeWin(open=False), "tie"),
    ({"own": "new"}, CodeWin(open=False), "tie"),
    ({}, CodeWin(open=True, since=NOW, episode=NOW, by="link", told=True), "code"),
    ({}, CodeWin(open=False, since=NOW, episode=NOW, by="quorum", closed="used", closed_at=NOW, pending=True), "tie"),
])
def test_tie_without_window(facts: dict[str, Any], code: CodeWin, state: str) -> None:
    r, f = row(CandData(peer=FORM, code=code)), snap(now=at(TIE_S), **facts)
    assert which(r, tied(), f) == "T24"
    nxt = fire(r, tied(), f)
    assert got(nxt).code == code and got(nxt).tie == TOLD and nxt.row.state == state
    assert [e.kind for e in nxt.emits] == [ti.TIE]
    assert got(fire(row(CandData(peer=FORM)), tied(), snap(now=at(TIE_S)))).code == WINDOW      # сверка: окно бывает


# ── закрытие отбоем ──────────────────────────────────────────────────────────
def test_tie_over_closes_tie_window(rig: Rig) -> None:
    quiet(rig)
    assert rig.calm() == "T25g" and rig.data().code == WINDOW and rig.state() == "code"
    rig.shift(CLEAR_S)
    assert rig.calm() == "T25"
    assert rig.data().code == replace(WINDOW, open=False, closed="tie_over", closed_at=at(TIE_S + CLEAR_S))
    assert rig.told(w.CODE_SHUT) == [] and rig.state() == "quiet"
    nxt = fire(row(CandData(peer=FORM, tie=WAITING, code=SAID), "code"), calm(), snap(now=at(CLEAR_S)))
    assert got(nxt).code == replace(SAID, open=False, closed="tie_over", closed_at=at(CLEAR_S))
    assert [e.kind for e in nxt.emits] == [ti.TIE_OVER]            # о закрытии окна ничьей отдельно не говорится


def test_tie_over_keeps_window_under_decision() -> None:
    r, f = row(taken("code", tie=WAITING, code=WINDOW), "code"), snap(now=at(CLEAR_S))
    assert ti.g_over(r, calm(), f)
    nxt = ti.over(r, calm(), f)
    assert got(nxt).code == WINDOW and nxt.row.state == "code"
    assert got(nxt).tie == replace(TOLD, told=False, over=at(CLEAR_S)) and got(nxt).taking is not None


@pytest.mark.parametrize("by", ["quorum", "link"])
def test_tie_over_keeps_foreign_window(by: str) -> None:
    foreign = replace(SAID, by=by)                                  # type: ignore[arg-type]
    r, f = row(CandData(peer=FORM, tie=WAITING, code=foreign), "code"), snap(now=at(CLEAR_S))
    assert which(r, calm(), f) == "T25"
    nxt = fire(r, calm(), f)
    assert got(nxt).code == foreign and got(nxt).tie == replace(TOLD, told=False, over=at(CLEAR_S))
    assert nxt.row.state == "code" and [e.kind for e in nxt.emits] == [ti.TIE_OVER]


# ── окно ничьей без ничьей ───────────────────────────────────────────────────
@pytest.mark.parametrize("tie", [None, replace(TOLD, told=False, over=NOW)])
def test_stale_tie_window_closed(tie: CandTie | None) -> None:
    r = row(CandData(peer=FORM, tie=tie, code=SAID), "code")
    assert which(r, calm(), snap(now=at(500))) == "T25w"
    nxt = fire(r, calm(), snap(now=at(500)))
    assert got(nxt).code == replace(SAID, open=False, closed="tie_over", closed_at=at(500))
    assert list(nxt.emits) == [] and got(nxt).tie == tie and nxt.row.state == "quiet"
    assert which(r, tied(at(480)), snap(now=at(500))) == "T25w"     # новая ничья до своего срока окно не держит


@pytest.mark.parametrize("data, tick", [
    (CandData(peer=FORM, tie=TOLD, code=WINDOW), "tied"),           # сказана
    (taken("code", code=WINDOW), "calm"),                           # решение есть
    (CandData(peer=FORM, code=replace(WINDOW, by="quorum")), "mute"),
    (CandData(peer=FORM, code=replace(WINDOW, by="link")), "mute"),
    (CandData(peer=FORM, code=replace(WINDOW, open=False)), "calm"),
])
def test_stale_tie_window_kept(data: CandData, tick: str) -> None:
    ev = {"tied": tied(), "calm": calm(), "mute": ct(None, tally=MUTE)}[tick]
    assert not ti.g_stale(row(data, "code"), ev, snap(now=at(500)))
    assert which(row(data, "code"), ev, snap(now=at(500))) != "T25w"
    assert ti.g_stale(row(CandData(peer=FORM, code=WINDOW), "code"), ev, snap(now=at(500)))


def test_code_failed_after_over_then_stale_closed(rig: Rig) -> None:
    quiet(rig)
    assert rig.code_in() == "T29" and rig.data().code.pending and not rig.data().code.open
    assert rig.calm() == "T25g"
    rig.shift(CLEAR_S)
    assert rig.calm() == "T25" and not rig.data().code.open and rig.data().code.pending
    assert rig.send("in:failed", failed()) == "T31"
    assert rig.data().code.open and rig.data().code.by == "tie" and rig.state() == "code"
    rig.shift(3)
    assert rig.calm() == "T25w"
    assert not rig.data().code.open and rig.data().code.closed == "tie_over" and rig.state() == "quiet"
    assert rig.data().code.closed_at == at(TIE_S + CLEAR_S + 3) and rig.told(w.CODE_SHUT) == []
    assert rig.calm() == ""


# ── соседи: окно по голосам и ввод кода ──────────────────────────────────────
def test_votes_window_resumes_after_over(rig: Rig) -> None:
    over(rig)
    assert rig.told(w.CODE_NEEDED) == [] and rig.state() == "quiet"
    assert rig.tick(None, tally=MUTE) == "W20"
    assert rig.data().code.open and rig.data().code.by == "quorum" and rig.state() == "code"
    assert [e.variant for e in rig.told(w.CODE_NEEDED)] == ["at_reserve", "at_primary"]
    assert rig.tick(None, tally=Tally(("a1",), ("a2",), ())) == "W21"


def test_votes_rules_wait_told_tie(rig: Rig) -> None:
    rig.shift(TIE_S)
    rig.fact(own="see")
    assert rig.tied() == "T24" and not rig.data().code.open         # сказана без окна
    rig.fact(own="uns")
    assert rig.tied(tally=MUTE) == "T26" and rig.tied(tally=MUTE) == ""      # без ничьей здесь открылось бы окно
    assert not rig.data().code.open and rig.told(w.CODE_NEEDED) == [] and rig.state() == "tie"


def test_votes_shut_waits_told_tie(rig: Rig) -> None:
    assert rig.tick(None, tally=MUTE) == "W20"
    window = rig.data().code
    rig.shift(TIE_S)
    assert rig.tied(tally=MUTE) == "T24" and rig.data().code == window       # окно кворума открыто — тихого нет
    assert rig.tied() == "T26" and rig.tied() == ""                 # кто-то видит: без ничьей окно закрылось бы
    assert rig.data().code == window and rig.told(w.CODE_SHUT) == [] and rig.state() == "code"


def test_code_in_from_tie_window(rig: Rig) -> None:
    quiet(rig)
    assert rig.code_in() == "T29"
    d = rig.data()
    assert d.taking is not None and d.taking.stage == "code" and d.tie == TOLD
    assert not d.code.open and d.code.pending and d.code.by == "tie" and rig.state() == "tie"
    assert len(rig.told(ti.TIE)) == 1 and rig.told(ti.TIE_OVER) == []
