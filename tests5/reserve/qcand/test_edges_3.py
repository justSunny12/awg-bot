"""Автомат `quorum_cand`: ничья — края порядка строк сверки, которые держат поведение, а не только перечень.

Одна сверка срабатывает одной строкой: окно по голосам закрывается раньше объявления ничьей, а объявление — раньше
уборки окна ничьей, оставшегося без ничьей."""
from __future__ import annotations

from dataclasses import replace

from awgbot.agent.quorum.model import Timing
from awgbot.agent.reserve.quorum import cand_win as w
from awgbot.agent.reserve.quorum.cand_model import CandData, CandTie, CodeWin
from tests5.reserve.qcand._make import FORM, NOW, at, fire, got, row, snap, tied, which

TIE_S = Timing().tie_s
BLIND = {"own": "uns"}


def test_votes_window_shut_before_tie_told() -> None:
    """Окно кворума открыто, ничья дошла до срока той же сверкой: сначала закрытие окна по голосам со своим событием,
    объявление — следующей сверкой, тихим окном в том же эпизоде."""
    opened = CodeWin(open=True, since=NOW, episode=NOW, by="quorum", told=True)
    r = row(CandData(peer=FORM, code=opened), "code")
    s = snap(now=at(TIE_S), **BLIND)
    assert which(r, tied(), s) == "W21"
    shut = fire(r, tied(), s)
    assert [e.kind for e in shut.emits] == [w.CODE_SHUT] and got(shut).tie is None
    assert got(shut).code.closed == "quorum" and not got(shut).code.open     # голосующих трое: решает её кворум
    assert which(shut.row, tied(), s) == "T24"
    said = fire(shut.row, tied(), s)
    assert got(said).tie == CandTie(since=NOW, told=True, over=None, y=1, v=s.base.v)
    assert got(said).code == replace(opened, since=at(TIE_S), by="tie", closed=None, closed_at=None)
    assert said.row.state == "code"


def test_tie_told_keeps_leftover_tie_window() -> None:
    """Окно ничьей осталось открытым после отбоя, а новая ничья дошла до срока: объявление первым — окно то же, не
    закрывается и заново не открывается."""
    left = CodeWin(open=True, since=NOW, episode=NOW, by="tie", told=True)
    past = CandTie(since=NOW, told=False, over=NOW, y=1, v=3)
    r = row(CandData(peer=FORM, tie=past, code=left), "code")
    s = snap(now=at(TIE_S + 40), **BLIND)
    assert which(r, tied(at(40)), s) == "T24"
    said = fire(r, tied(at(40)), s)
    assert got(said).code == left and said.row.state == "code"
    assert got(said).tie == CandTie(since=at(40), told=True, over=None, y=1, v=s.base.v)
    assert which(said.row, tied(at(40)), s) == ""
