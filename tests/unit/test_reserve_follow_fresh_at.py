"""Момент «данные актуальны на …» у основы в следовании (agent/reserve/journal/follow.py —
`_follow_fresh_at`): самый поздний момент среди последних применённых событий держателя, а не
момент последнего по номеру.

Цена ошибки: перенесённая правка хвоста несёт момент своего решения — он раньше соседних событий;
окажись она последней применённой, карточка и уведомление об отставании назвали бы данные старее,
чем они есть.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import awgbot.domain.services.reserve.journal.follow  # noqa: F401 — сборка прежнего пути ставит модулю его соседей
from awgbot.agent.reserve.journal import follow

pytestmark = pytest.mark.unit

EARLY = "2026-11-10T10:30:00.000+00:00"
LATE = "2026-11-10T10:45:00.000+00:00"
LATE_OTHER_ZONE = "2026-11-10T15:50:00.000+05:00"        # 10:50 по UTC — позже LATE, хотя строкой «меньше» не скажешь


class _Db:
    def __init__(self, events):
        self._events = [SimpleNamespace(i=i, at=at) for i, at in events]

    def jrn_events_after(self, after, limit=256, epoch=None):
        return [ev for ev in self._events if ev.i > after][:limit]


def _at(events, applied):
    return follow._follow_fresh_at(SimpleNamespace(db=_Db(events)), applied)


def test_the_latest_moment_wins_over_the_last_number():
    assert _at([(1, EARLY), (2, LATE), (3, EARLY)], 3) == LATE


def test_moments_are_compared_as_moments_not_as_strings():
    assert _at([(1, LATE), (2, LATE_OTHER_ZONE), (3, EARLY)], 3) == LATE_OTHER_ZONE


def test_events_past_the_applied_one_do_not_count():
    assert _at([(1, EARLY), (2, EARLY), (3, LATE)], 2) == EARLY


def test_no_last_applied_event_here_means_no_moment():
    assert _at([(1, LATE)], 2) == ""
    assert _at([], 0) == ""


def test_unreadable_moments_fall_back_to_the_last_event_as_before():
    assert _at([(1, "DUMMY"), (2, "")], 2) == ""
    assert _at([(1, LATE), (2, "DUMMY")], 2) == LATE
