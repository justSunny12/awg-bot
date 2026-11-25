"""Карточка «голоса о моём боте»: голосующие, взгляд и его момент, «молчит», счёт «да», роль, ограждение и ничья."""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.reserve.fsm.views import Fenced
from awgbot.agent.wire.gwchan.snapshot import QuoSnap
from awgbot.agent.wire.quorum.words import QView
from tests5.reserve.qbuild._units import make, watched

SAID = "2026-01-15T11:59:00+03:00"
SINCE = "2026-01-15T11:40:00+03:00"
FRESH = {"b": 1.0, "a1": 2.0, "a2": 3.0}


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def qview(**kw):
    body = dict(l="a", g=3, w="see", since=SAID, e=7)
    body.update(kw)
    return QView(**body)


def row(mine, node):
    return next(v for v in mine.members if v.node == node)


# ── карточки нет ─────────────────────────────────────────────────────────────
def test_no_pair_no_card():
    rig = make()
    rig.st = None
    assert rig.card.mine() is None


def test_no_acting_members_no_card():
    rig = make()
    rig.put(g=0, members=())
    assert rig.card.mine() is None


@pytest.mark.parametrize("source", ["st_part", "away", "tally", "ages", "views", "role", "lead_view"])
def test_a_failing_read_is_not_shown_as_no_quorum(source):
    """Цена ошибки: сбой чтения показан человеку как «кворума нет»."""
    rig = make()
    rig.ages = dict(FRESH)
    rig.breaks(source)
    with pytest.raises(RuntimeError):
        rig.card.mine()


# ── состав ───────────────────────────────────────────────────────────────────
def test_with_the_leader_here_the_other_server_and_the_gateways_vote():
    rig = make()
    mine = rig.card.mine()
    assert (mine.voters, mine.threshold, mine.leader_here) == (3, 2, True)
    assert [v.node for v in mine.members] == ["b", "a1", "a2"]
    assert [v.slot for v in mine.members] == [None, 1, 2]


def test_away_the_own_server_and_the_gateways_vote_and_nothing_is_counted():
    """Цена ошибки: в отъезде карточка показывает счёт проб, которого у этого сервера нет."""
    rig = make()
    rig.away = True
    rig.ages = dict(FRESH, a=1.0)
    rig.views = {"a": "see", "a1": "see", "a2": "see"}
    rig.gw.word(1, qview(w="uns"))
    mine = rig.card.mine()
    assert (mine.voters, mine.threshold, mine.leader_here, mine.yes) == (3, 2, False, None)
    assert [v.node for v in mine.members] == ["a", "a1", "a2"]
    assert [v.slot for v in mine.members] == [None, 1, 2]
    assert all(v.age is None and v.silent for v in mine.members)
    assert [v.view for v in mine.members] == ["new", "uns", "new"]
    assert rig.lead.calls_of("ages") == [] and rig.lead.calls_of("views") == []


# ── взгляд ───────────────────────────────────────────────────────────────────
def test_the_view_by_probes_wins_over_the_word_of_the_gateway():
    rig = make()
    rig.ages, rig.views = {"a1": 3.0}, {"a1": "see"}
    rig.gw.word(1, qview(w="uns"))
    assert row(rig.card.mine(), "a1").view == "see"


def test_without_probes_the_word_of_the_gateway_is_shown():
    rig = make()
    rig.gw.word(1, qview(w="sus"))
    rig.gw.snap(2, QuoSnap(w="held", since=SINCE, g=3, e=7, q=1))
    mine = rig.card.mine()
    assert [v.view for v in mine.members] == ["new", "sus", "held"]


def test_nothing_known_is_shown_as_new():
    rig = make()
    assert [v.view for v in rig.card.mine().members] == ["new", "new", "new"]


def test_a_view_of_the_machine_without_a_probe_is_not_shown():
    rig = make()
    rig.views = {"b": "see", "a1": "see"}
    rig.gw.word(1, qview(w="uns"))
    mine = rig.card.mine()
    assert (row(mine, "b").view, row(mine, "a1").view) == ("new", "uns")


def test_a_probe_without_a_view_falls_back_to_the_word():
    rig = make()
    rig.ages = {"a1": 2.0, "a2": 2.0}
    rig.gw.word(1, qview(w="held"))
    mine = rig.card.mine()
    assert (row(mine, "a1").view, row(mine, "a1").age) == ("held", 2)
    assert (row(mine, "a2").view, row(mine, "a2").age) == ("new", 2)


def test_the_view_of_the_clone_is_not_shown():
    rig = make()
    rig.gw.word(1, qview(w="uns", t="r"))
    assert row(rig.card.mine(), "a1").view == "new"


# ── момент взгляда ───────────────────────────────────────────────────────────
def test_the_moment_comes_from_the_word_of_the_gateway():
    rig = make()
    rig.ages, rig.views = dict(FRESH), {"b": "see", "a1": "see", "a2": "see"}
    rig.gw.word(1, qview(since=SINCE))
    mine = rig.card.mine()
    assert row(mine, "a1").since == SINCE
    assert row(mine, "a2").since is None, "слова не было — момента нет"
    assert row(mine, "b").since is None, "второй сервер слов шлюза не шлёт"


@pytest.mark.parametrize("since", ["", "DUMMY", "15.01.2026 11:40"])
def test_an_unreadable_moment_is_no_moment(since):
    rig = make()
    rig.gw.word(1, qview(since=since))
    assert row(rig.card.mine(), "a1").since is None


# ── «молчит» ─────────────────────────────────────────────────────────────────
def test_no_probes_is_silence():
    rig = make()
    assert all(v.age is None and v.silent for v in rig.card.mine().members)


def test_silence_starts_past_the_window():
    """Цена ошибки: голос на границе окна показан молчащим (или молчащий — голосующим)."""
    rig = make()
    window = rig.st.tm.yes_window_seconds
    rig.ages = {"b": window + 0.9, "a1": window + 1.0, "a2": 0.2}
    mine = rig.card.mine()
    assert (row(mine, "b").age, row(mine, "b").silent) == (window, False)
    assert (row(mine, "a1").age, row(mine, "a1").silent) == (window + 1, True)
    assert (row(mine, "a2").age, row(mine, "a2").silent) == (0, False)


def test_the_window_is_the_digit_of_the_leader():
    rig = make()
    rig.put(tm=replace(rig.st.tm, yes_window_seconds=5))
    rig.ages = {"b": 5.5, "a1": 6.0}
    mine = rig.card.mine()
    assert (row(mine, "b").silent, row(mine, "a1").silent) == (False, True)


def test_without_the_machine_everyone_is_silent():
    rig = make()
    rig.tally = None
    rig.ages, rig.views = dict(FRESH), {"b": "see", "a1": "see", "a2": "see"}
    mine = rig.card.mine()
    assert all(v.age is None and v.silent for v in mine.members)
    assert rig.lead.calls_of("ages") == [] and rig.lead.calls_of("views") == []


# ── счёт «да» ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("views, ages, yes", [
    ({"b": "see", "a1": "see", "a2": "uns"}, FRESH, 2),
    ({"b": "held", "a1": "uns", "a2": "uns"}, FRESH, 1),
    ({"b": "see", "a1": "see", "a2": "see"}, {"b": 1.0, "a1": 100.0, "a2": 1.0}, 2),
    ({"b": "sus", "a1": "new", "a2": "see"}, FRESH, 1),
    ({"b": "see", "a1": "see", "a2": "see"}, {"b": 1.0}, 1),
    ({}, {}, 0),
])
def test_yes_counts_fresh_seeing_voters(views, ages, yes):
    rig = make()
    rig.views, rig.ages = dict(views), dict(ages)
    assert rig.card.mine().yes == yes


def test_a_word_of_a_gateway_is_not_a_vote():
    rig = make()
    rig.gw.word(1, qview(w="see"))
    rig.gw.word(2, qview(w="see"))
    assert rig.card.mine().yes == 0


def test_without_the_machine_there_is_no_count():
    rig = make()
    rig.tally = None
    rig.views, rig.ages = {"b": "see"}, dict(FRESH)
    assert rig.card.mine().yes is None


def test_away_there_is_no_count():
    rig = make()
    rig.away = True
    rig.views, rig.ages = {"a1": "see"}, dict(FRESH)
    assert rig.card.mine().yes is None


# ── роль ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("role", ["lead", "fenced", "follow"])
def test_the_role_of_the_machine_is_shown_as_is(role):
    rig = make()
    rig.role = role
    assert rig.card.mine().role == role


@pytest.mark.parametrize("away, role", [(False, "lead"), (True, "follow")])
def test_without_the_machine_the_role_follows_the_departure(away, role):
    rig = make()
    rig.tally, rig.role, rig.away = None, None, away
    assert rig.card.mine().role == role


# ── ограждение и ничья ───────────────────────────────────────────────────────
def fenced(since=SINCE):
    return Fenced(since=since, told=False, start=False, hold=False)


def test_the_fence_moment_comes_from_the_row():
    rig = make()
    rig.role, rig.lv = "fenced", replace(rig.lv, state="fenced", fenced=fenced())
    assert rig.card.mine().fenced_since == SINCE


def test_a_fenced_role_without_a_fence_in_the_row_has_no_moment():
    rig = make()
    rig.role = "fenced"
    assert rig.card.mine().fenced_since is None


def test_a_leading_role_hides_the_fence_of_the_row():
    rig = make()
    rig.lv = replace(rig.lv, fenced=fenced())
    assert rig.card.mine().fenced_since is None


def test_without_the_machine_neither_fence_nor_tie_is_shown():
    rig = make()
    rig.tally, rig.role = None, "fenced"
    rig.lv = replace(rig.lv, state="fenced", fenced=fenced(), tie_since=SINCE)
    mine = rig.card.mine()
    assert (mine.fenced_since, mine.tie_since) == (None, None)
    assert rig.lv_calls == 1


def test_away_neither_fence_nor_tie_is_shown():
    rig = make()
    rig.away, rig.role = True, "fenced"
    rig.lv = replace(rig.lv, fenced=fenced(), tie_since=SINCE)
    mine = rig.card.mine()
    assert (mine.fenced_since, mine.tie_since) == (None, None)


def test_the_tie_moment_comes_from_the_row():
    rig = make()
    assert rig.card.mine().tie_since is None
    rig.lv = replace(rig.lv, state="tie", tie_since=SINCE)
    assert rig.card.mine().tie_since == SINCE


@pytest.mark.parametrize("away, machine", [(False, True), (False, False), (True, True)])
def test_back_is_never_set_here(away, machine):
    rig = make()
    rig.away = away
    if not machine:
        rig.tally = None
    assert rig.card.mine().back is False
