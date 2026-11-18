"""Самопроверка подставных часов.

Цена ошибки: часы, которые идут сами или отматываются назад, делают тесты сроков (подписка, срок
события, повтор такта) зависимыми от скорости машины либо проверяют то, чего у хоста не бывает.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from awgbot.agent.kernel.clock import STORE_TZ
from tests5.kit import T0, FakeClock


def test_time_stands_still_until_the_test_moves_it():
    """«Сейчас» не меняется между чтениями: срок, проверяемый дважды, не «истекает» сам."""
    c = FakeClock()
    first = c.clock.now()
    assert c.clock.now() == first == T0, "часы пошли без слова теста"
    assert c.shift(minutes=31) == T0 + timedelta(minutes=31)
    assert c.clock.now() == T0 + timedelta(minutes=31), "сдвиг не виден часам модуля"


def test_the_kernel_clock_sees_the_moment_in_the_store_zone():
    """Момент строкой хранения — со смещением пояса хранения: так их сравнивает база."""
    c = FakeClock(datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc))
    assert c.moment() == "2026-01-15T12:00:00+03:00", "момент не в поясе хранения"
    assert c.clock.after(90) == "2026-01-15T12:01:30+03:00"
    assert not c.clock.passed("2026-01-15T12:00:01+03:00")
    c.shift(seconds=1)
    assert c.clock.passed("2026-01-15T12:00:01+03:00"), "срок, до которого дошли часы, не наступил"


@pytest.mark.parametrize("move", [lambda c: c.shift(seconds=-1), lambda c: c.set(T0 - timedelta(seconds=1)),
                                  lambda c: c.set(datetime(2026, 1, 15, 12, 0))])
def test_time_does_not_go_back_and_has_a_zone(move):
    """Назад часы не идут, момент без пояса не принимается: тест «отмотки» — ошибка теста."""
    c = FakeClock()
    with pytest.raises(ValueError):
        move(c)
    assert c.now() == T0, "отказанный сдвиг всё-таки сдвинул часы"


def test_a_naive_start_is_refused():
    with pytest.raises(ValueError):
        FakeClock(datetime(2026, 1, 15, 12, 0))
    assert FakeClock().now().tzinfo == STORE_TZ


def test_the_monotonic_clock_follows_the_shifts_and_nothing_else():
    """Монотонные часы стенда идут только по `shift`: срок ожидания модуля (не дольше N секунд) наступает по
    слову теста, а не через N настоящих секунд."""
    c = FakeClock()
    first = c.monotonic()
    assert c.monotonic() == first, "монотонные часы пошли без слова теста"
    c.shift(seconds=61)
    assert c.monotonic() - first == 61.0, "сдвиг не виден монотонным часам"
