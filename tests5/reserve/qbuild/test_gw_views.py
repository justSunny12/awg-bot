"""Память взглядов своих шлюзов со слов: слово `qview` канала, блок `quo` снимка, открытые сессии."""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.quorum.serve_model import GwView
from awgbot.agent.wire.gwchan.snapshot import QuoSnap
from awgbot.agent.wire.quorum.nodes import MAX_SLOT
from awgbot.agent.wire.quorum.probe import ProbeInfo
from awgbot.agent.wire.quorum.words import QView
from tests5.reserve.qbuild._units import codes, lines, make, watched

SAID = "2026-01-15T11:59:00+03:00"
SNAPPED = "2026-01-15T11:58:00+03:00"


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def qview(**kw):
    body = dict(l="a", g=3, w="see", since=SAID, e=7)
    body.update(kw)
    return QView(**body)


def qsnap(**kw):
    body = dict(w="see", since=SNAPPED, g=3, e=7, q=1)
    body.update(kw)
    return QuoSnap(**body)


# ── слово канала ─────────────────────────────────────────────────────────────
def test_a_word_about_the_server_is_kept_whole():
    """Цена ошибки: карточка показывает взгляд шлюза без момента или справки ответчика."""
    rig = make()
    info = ProbeInfo(hs=2, flow=True, at=SAID)
    assert rig.gw.word(1, qview(i=info, n=5)) is True
    assert rig.gw.get("a1") == GwView(w="see", since=SAID, e=7, g=3, at=rig.clock.moment(), via="link", i=info)


def test_a_word_about_the_clone_lies_beside_the_word_about_the_server():
    rig = make()
    rig.gw.word(1, qview(w="see"))
    assert rig.gw.word(1, qview(w="uns", t="r")) is True
    assert rig.gw.get("a1", "r").w == "uns"
    assert rig.gw.get("a1", "h").w == "see", "слово о клоне стёрло взгляд о сервере"
    assert set(rig.gw.all()) == {("a1", "h"), ("a1", "r")}


def test_the_second_word_of_a_target_replaces_the_first():
    rig = make()
    rig.gw.word(2, qview(w="see", e=7))
    rig.clock.shift(seconds=5)
    rig.gw.word(2, qview(w="sus", e=8))
    got = rig.gw.get("a2")
    assert (got.w, got.e, got.at) == ("sus", 8, rig.clock.moment())
    assert len(rig.gw.all()) == 1


def test_a_word_without_a_pair_is_not_taken(caplog):
    rig = make(role=None)
    assert rig.gw.word(1, qview()) is False
    assert rig.gw.all() == {}
    assert codes(caplog) == []


def test_a_word_of_the_other_line_is_refused(caplog):
    """Цена ошибки: взгляд о чужом лидере показан как взгляд о моём."""
    rig = make()
    assert rig.gw.word(1, qview(l="b")) is False
    assert rig.gw.all() == {}
    assert [a[1:] for a in lines(caplog, "gwview_line")] == [(1, "b")]


@pytest.mark.parametrize("slot", [0, MAX_SLOT + 1])
def test_a_word_of_a_slot_outside_the_node_plan_is_refused(caplog, slot):
    rig = make()
    assert rig.gw.word(slot, qview()) is False
    assert rig.gw.all() == {}
    assert [a[1:] for a in lines(caplog, "gwview_slot")] == [(slot,)]


def test_the_acceptor_keeps_views_of_its_own_line():
    rig = make(role="acceptor")
    assert rig.gw.word(1, qview(l="b")) is True
    assert rig.gw.get("b1").w == "see"
    assert rig.gw.word(1, qview(l="a")) is False


# ── блок снимка ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("quo", [None, qsnap(w=""), qsnap(w="bogus")])
def test_a_snapshot_without_a_known_view_changes_nothing(caplog, quo):
    rig = make()
    assert rig.gw.snap(1, quo) is False
    assert rig.gw.all() == {}
    assert codes(caplog) == []


def test_a_snapshot_without_a_pair_changes_nothing(caplog):
    rig = make(role=None)
    assert rig.gw.snap(1, qsnap()) is False
    assert rig.gw.all() == {}
    assert codes(caplog) == []


def test_a_snapshot_of_a_slot_outside_the_node_plan_changes_nothing(caplog):
    rig = make()
    assert rig.gw.snap(0, qsnap()) is False
    assert rig.gw.snap(MAX_SLOT + 1, qsnap()) is False
    assert rig.gw.all() == {}
    assert codes(caplog) == []


def test_the_first_snapshot_makes_a_record(caplog):
    rig = make()
    assert rig.gw.snap(1, qsnap(w="held", e=9, g=4)) is True
    assert rig.gw.get("a1") == GwView(w="held", since=SNAPPED, e=9, g=4, at=rig.clock.moment(), via="snap", i=None)
    assert codes(caplog) == []


def test_a_snapshot_does_not_override_a_word_with_the_same_view(caplog):
    """Цена ошибки: момент и справка из слова канала теряются на каждом снимке."""
    rig = make()
    info = ProbeInfo(hs=1, flow=False, at="")
    rig.gw.word(1, qview(w="see", i=info))
    assert rig.gw.snap(1, qsnap(w="see", e=8)) is False
    got = rig.gw.get("a1")
    assert (got.via, got.since, got.e, got.i) == ("link", SAID, 7, info)
    assert codes(caplog) == []


def test_a_snapshot_with_another_view_replaces_a_word(caplog):
    rig = make()
    rig.gw.word(1, qview(w="see", i=ProbeInfo(hs=1)))
    assert rig.gw.snap(1, qsnap(w="uns")) is True
    got = rig.gw.get("a1")
    assert (got.via, got.w, got.since, got.i) == ("snap", "uns", SNAPPED, None)
    assert codes(caplog) == []


def test_the_same_snapshot_does_not_move_the_moment(caplog):
    rig = make()
    assert rig.gw.snap(1, qsnap()) is True
    at = rig.gw.get("a1").at
    rig.clock.shift(seconds=30)
    assert rig.gw.snap(1, qsnap(q=2, qf="ab" * 8)) is False, "поля ключа кворума взгляда не меняют"
    assert rig.gw.get("a1").at == at
    assert codes(caplog) == []


def test_a_snapshot_with_a_new_epoch_replaces_a_snapshot(caplog):
    rig = make()
    rig.gw.snap(1, qsnap(e=7))
    rig.clock.shift(seconds=30)
    assert rig.gw.snap(1, qsnap(e=8)) is True
    got = rig.gw.get("a1")
    assert (got.e, got.at, got.via) == (8, rig.clock.moment(), "snap")
    assert codes(caplog) == []


def test_a_snapshot_does_not_touch_the_view_of_the_clone(caplog):
    rig = make()
    rig.gw.word(1, qview(w="uns", t="r"))
    assert rig.gw.snap(1, qsnap(w="see")) is True
    got = rig.gw.get("a1", "r")
    assert (got.w, got.via) == ("uns", "link")
    assert rig.gw.get("a1", "h").via == "snap"
    assert codes(caplog) == []


# ── сессии и память ──────────────────────────────────────────────────────────
def test_open_sessions_are_tracked_by_slot():
    rig = make()
    assert rig.gw.alive(1) is False
    rig.gw.opened(1)
    assert rig.gw.alive(1) is True and rig.gw.alive(2) is False
    rig.gw.closed(1)
    assert rig.gw.alive(1) is False
    rig.gw.closed(1)                      # повторное закрытие безвредно
    assert rig.gw.alive(1) is False


def test_closing_a_session_keeps_the_views():
    """Цена ошибки: карточка теряет последний взгляд шлюза, как только его канал моргнул."""
    rig = make()
    rig.gw.opened(1)
    rig.gw.word(1, qview())
    rig.gw.closed(1)
    assert rig.gw.get("a1").w == "see"


def test_forget_drops_views_and_sessions():
    rig = make()
    rig.gw.opened(1)
    rig.gw.word(1, qview())
    rig.gw.word(1, qview(t="r"))
    rig.gw.forget()
    assert rig.gw.all() == {}
    assert rig.gw.get("a1") is None
    assert rig.gw.alive(1) is False


def test_all_gives_a_copy():
    rig = make()
    rig.gw.word(1, qview())
    got = rig.gw.all()
    got.clear()
    assert set(rig.gw.all()) == {("a1", "h")}
