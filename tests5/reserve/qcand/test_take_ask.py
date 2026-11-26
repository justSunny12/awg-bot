"""Автомат `quorum_cand`: стадия просьбы лидеру — его отказ (`busy`, `quorum`), срок ответа и повтор просьбы,
согласие лидера (отдаёт пользователей сам) и его срок."""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.move.table_model import EPH_WAIT_S, PKG_WAIT_S
from awgbot.agent.reserve.quorum.cand_model import ASK_BUSY_MAX
from awgbot.agent.wire.pair.words import AskNo
from awgbot.agent.wire.quorum.words import QMem
from tests5.reserve.qcand._make import FORM, NOW, WP, Rig, asking, at, fire, make, qt, row, snap, taken, which

ASK_NO = "word:ask_no"


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    r = make(tmp_path)
    r.fact(st_g=1)
    assert r.send(WP, QMem("a", 1, FORM.members)) == "T01"
    return r


# ── просьба лидеру: отказ и сроки ────────────────────────────────────────────
def test_ask_no_busy_counts_and_rearms(rig: Rig) -> None:
    asking(rig)
    rig.shift(5)
    assert rig.send(ASK_NO, AskNo("busy")) == "T38b"
    d = rig.data()
    assert (d.taking.busy, d.taking.stage, d.stage_at) == (1, "ask", at(5))
    rig.shift(9)
    assert rig.refresh() == ""                                      # срок идёт от отказа, не от просьбы


def test_ask_no_quorum_goes_points(rig: Rig) -> None:
    asking(rig)
    rig.shift(5)
    assert rig.send(ASK_NO, AskNo("quorum")) == "T38q"
    d = rig.data()
    assert (d.taking.stage, d.taking.busy, d.stage_at) == ("points", 0, at(5))
    assert len(rig.effects()) == 1                                  # только первая просьба


def test_ask_no_outside_ask_ignored(rig: Rig) -> None:
    assert rig.send(ASK_NO, AskNo("busy")) == "" and rig.send(ASK_NO, AskNo("quorum")) == ""
    rig.decided()
    assert rig.send(ASK_NO, AskNo("busy")) == "" and rig.send(ASK_NO, AskNo("quorum")) == ""
    assert which(row(taken("points")), Event(ASK_NO, AskNo("busy")), snap()) == ""


def test_ask_timeout_goes_points(rig: Rig) -> None:
    asking(rig)
    rig.shift(10)
    assert rig.refresh() == "T16c"
    d = rig.data()
    assert (d.taking.stage, d.stage_at) == ("points", at(10)) and len(rig.said("Ask")) == 1
    assert rig.refresh() == "P16"


def test_ask_before_timeout_no_transition(rig: Rig) -> None:
    asking(rig)
    rig.shift(9)
    assert rig.refresh() == ""
    rig.shift(1)
    assert rig.refresh() == "T16c"
    assert which(row(taken("ask", stage_at=None)), qt(), snap(now=at(600))) == ""


def test_ask_busy_repeats_ask(rig: Rig) -> None:
    asking(rig)
    rig.send(ASK_NO, AskNo("busy"))
    for n in (1, 2):                                                # молчит — просьба идёт каждые `ask_s`
        rig.shift(10)
        assert rig.refresh() == "T16c"
        d = rig.data()
        assert (d.taking.stage, d.taking.busy, d.stage_at) == ("ask", 1, at(10 * n))
        assert rig.said("Ask") == [{"once": True, "since": NOW, "kind": "dead"}] * (1 + n)


def test_ask_busy_limit_goes_points(rig: Rig) -> None:
    asking(rig)
    for _ in range(ASK_BUSY_MAX):
        assert rig.send(ASK_NO, AskNo("busy")) == "T38b"
    rig.shift(10)
    assert rig.refresh() == "T16c"
    assert rig.data().taking.stage == "points" and rig.data().taking.busy == ASK_BUSY_MAX
    assert len(rig.said("Ask")) == 1
    assert which(row(taken("ask", busy=ASK_BUSY_MAX - 1)), qt(), snap(now=at(10))) == "T16c"
    assert fire(row(taken("ask", busy=ASK_BUSY_MAX - 1)), qt(), snap(now=at(10))).effects != ()


def test_ask_busy_dead_link_goes_points(rig: Rig) -> None:
    asking(rig)
    rig.send(ASK_NO, AskNo("busy"))
    rig.fact(peer_alive=False)
    rig.shift(10)
    assert rig.refresh() == "T16c"
    assert rig.data().taking.stage == "points" and len(rig.said("Ask")) == 1


def test_leaving_marks_agreed(rig: Rig) -> None:
    asking(rig)
    rig.fact(peer_leaving=True)
    rig.shift(3)
    assert rig.refresh() == "T16a"
    assert rig.data().agreed_at == at(3) and rig.data().taking.stage == "ask"
    assert which(row(taken("ask", asked=False)), qt(), snap(peer_leaving=True)) == ""    # просьба не уходила


def test_agreed_waits_while_leaving(rig: Rig) -> None:
    asking(rig)
    rig.fact(peer_leaving=True)
    rig.refresh()
    rig.shift(PKG_WAIT_S + EPH_WAIT_S - 1)
    assert rig.refresh() == ""                                      # и срок ответа на просьбу больше не идёт
    assert rig.data().taking.stage == "ask"


def test_agreed_timeout_goes_points(rig: Rig) -> None:
    asking(rig)
    rig.fact(peer_leaving=True)
    rig.refresh()
    rig.shift(PKG_WAIT_S + EPH_WAIT_S)
    assert rig.refresh() == "T16b"
    d = rig.data()
    assert (d.taking.stage, d.stage_at, d.agreed_at) == ("points", at(PKG_WAIT_S + EPH_WAIT_S), None)


def test_agreed_no_longer_leaving_goes_points(rig: Rig) -> None:
    asking(rig)
    rig.fact(peer_leaving=True)
    rig.refresh()
    rig.fact(peer_leaving=False)
    rig.shift(1)
    assert rig.refresh() == "T16b"
    assert (rig.data().taking.stage, rig.data().agreed_at) == ("points", None)
