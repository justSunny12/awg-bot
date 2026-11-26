"""Взгляд голосующего второго сервера о моём боте по каналу пары и счёт отъезда в карточке «голоса о моём боте»."""
from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from awgbot.agent.quorum.model import Tally
from awgbot.agent.reserve.res.model import Seen
from awgbot.agent.wire.quorum.words import QView
from tests5.reserve.qbuild._units import codes, make, watched

SINCE = "2026-01-02T03:04:05+00:00"


@pytest.fixture(autouse=True)
def _watched(caplog):
    yield from watched(caplog)


def word(**kw: Any) -> QView:
    base: Any = QView(l="a", g=3, w="sus", since=SINCE, e=7)
    return replace(base, **kw)


def server_row(rig: Any) -> Any:
    mine = rig.card.mine()
    return next(row for row in mine.members if row.node == "b")


def test_her_view_is_shown_by_the_word_while_there_is_no_count(caplog):
    """Цена ошибки: без счёта по пробам карточка показывает второй сервер «ещё не смотрел», хотя он сказал взгляд."""
    rig = make()
    rig.tally = None
    assert rig.gw.pair_word(word()) is True
    row = server_row(rig)
    clock = rig.clock.clock
    assert (row.view, row.since, row.slot) == ("sus", clock.moment(clock.parse(SINCE)), None)


def test_with_a_count_the_view_goes_by_the_probes_and_the_moment_by_the_word(caplog):
    """Цена ошибки: карточка показывает взгляд со слова, а счёт лидера идёт по пробам — они расходятся."""
    rig = make()
    rig.tally = Tally(yes=("b",), no=(), silent=("a1", "a2"))
    rig.views, rig.ages = {"b": "see"}, {"b": 1.0}
    assert rig.gw.pair_word(word()) is True
    row = server_row(rig)
    clock = rig.clock.clock
    assert (row.view, row.since, row.silent) == ("see", clock.moment(clock.parse(SINCE)), False)


@pytest.mark.parametrize("change", [{"l": "b"}, {"t": "r"}])
def test_a_view_about_another_line_or_about_the_clone_is_not_taken(caplog, change):
    """Цена ошибки: взгляд о чужом ответчике ложится в карточку моего бота."""
    rig = make()
    rig.tally = None
    assert rig.gw.pair_word(word(**change)) is False
    assert rig.gw.all() == {} and server_row(rig).view == "new"
    assert "gwview_line" not in codes(caplog), "строку о слове, которое никто не взял, пишет таблица слов"


def test_without_a_pair_the_word_is_not_taken_and_the_removal_forgets_it(caplog):
    lone = make(role=None)
    assert lone.gw.pair_word(word()) is False
    rig = make()
    assert rig.gw.pair_word(word()) is True and rig.gw.all()
    rig.gw.forget()
    assert rig.gw.all() == {}


# ── счёт отъезда ─────────────────────────────────────────────────────────────
def test_away_with_a_known_count_the_card_shows_the_count_about_the_clone(caplog):
    """Цена ошибки: диалог возврата «сразу» не видит, сколько голосующих видят бот у второго сервера."""
    rig = make()
    rig.away, rig.back_seen = True, Seen(y=2, v=3)
    mine = rig.card.mine()
    assert (mine.back, mine.yes, mine.voters, mine.leader_here) == (True, 2, 3, False)


def test_away_without_a_count_the_card_is_as_before(caplog):
    rig = make()
    rig.away = True
    mine = rig.card.mine()
    assert (mine.back, mine.yes, mine.voters) == (False, None, len(mine.members))


def test_at_home_the_count_about_the_clone_is_not_asked(caplog):
    """Цена ошибки: дома карточка берёт устаревший счёт отъезда вместо счёта лидера."""
    rig = make()
    rig.back_seen = Seen(y=1, v=3)
    mine = rig.card.mine()
    assert mine.back is False and mine.leader_here and rig.back_calls == 0
