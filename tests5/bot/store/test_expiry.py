"""Сроки снимков и «Скрыть»: полночь пояса показа после 30 дней, первый момент дня в сутки перехода, «Скрыть»
не переживает предел удаления к следующему такту; пояс и «сейчас» — аргументами."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from awgbot.bot.store import expiry
from awgbot.proto.types import SHAPES, Moment

UTC3 = timezone(timedelta(hours=3))
NOW = datetime(2026, 11, 5, 14, 5, tzinfo=UTC3)


def test_expiry_is_the_show_zone_midnight_after_thirty_days():
    exp = expiry.expires_at(NOW, UTC3)
    assert exp == datetime(2026, 12, 6, tzinfo=UTC3)
    life = (exp - NOW).total_seconds()
    assert expiry.TTL_S < life <= expiry.TTL_S + 86400


def test_expiry_counts_the_date_in_the_show_zone_not_in_the_moment_offset():
    late = datetime(2026, 11, 5, 22, 30, tzinfo=timezone.utc)        # уже 6-е в поясе показа
    assert expiry.expires_at(late, UTC3) == datetime(2026, 12, 7, tzinfo=UTC3)
    assert expiry.expires_at(late, timezone.utc) == datetime(2026, 12, 6, tzinfo=timezone.utc)


def test_expiry_on_a_day_without_midnight_is_the_first_moment_of_that_day():
    tz = ZoneInfo("America/Santiago")
    day = datetime(2026, 9, 6, tzinfo=tz)
    assert day.utcoffset() != datetime(2026, 9, 6, 3, tzinfo=tz).utcoffset()   # в этот день часы переводят
    at = datetime(2026, 8, 6, 12, tzinfo=tz)
    exp = expiry.expires_at(at, tz)
    assert exp.astimezone(tz).date() == day.date()
    assert (exp - timedelta(seconds=1)).astimezone(tz).date() == day.date() - timedelta(days=1)


def test_due_at_the_moment_and_unreadable_is_due():
    exp = expiry.iso(expiry.expires_at(NOW, UTC3))
    end = expiry.expires_at(NOW, UTC3)
    assert not expiry.is_due(exp, end - timedelta(seconds=1))
    assert expiry.is_due(exp, end)
    assert expiry.is_due(exp, end.astimezone(timezone.utc))
    assert expiry.is_due("not a moment", NOW)


def test_moments_are_stored_in_the_wire_form():
    assert SHAPES[Moment](expiry.iso(NOW.replace(microsecond=123456)))
    assert expiry.parse(expiry.iso(NOW)) == NOW


def test_older_than_compares_absolute_time_and_unreadable_is_oldest():
    at = expiry.iso(NOW)
    assert not expiry.older_than(at, 3600, NOW + timedelta(seconds=3600))
    assert expiry.older_than(at, 3600, NOW + timedelta(seconds=3601))
    assert expiry.older_than("", 10 ** 9, NOW)


@pytest.mark.parametrize("tz, now", [
    (timezone.utc, datetime(2026, 11, 5, 12, tzinfo=timezone.utc)),
    (ZoneInfo("Europe/Berlin"), datetime(2026, 10, 25, 12, tzinfo=ZoneInfo("Europe/Berlin"))),
    (ZoneInfo("America/Santiago"), datetime(2026, 9, 5, 12, tzinfo=ZoneInfo("America/Santiago"))),
])
def test_hide_is_hopeless_when_the_next_tick_comes_past_the_delete_limit(tz, now):
    """Следующий такт — полночь пояса показа + 6 минут, счёт возраста — по абсолютному времени."""
    day = now.date() + timedelta(days=1)
    tick = datetime(day.year, day.month, day.day, tzinfo=tz) + timedelta(seconds=expiry.TICK_END_S)
    # вычитание у моментов одного пояса идёт по стенным часам — счёт ведётся в UTC
    edge = tick.astimezone(timezone.utc) - timedelta(seconds=expiry.DELETE_LIMIT_S - expiry.TICK_MARGIN_S)
    assert expiry.hide_hopeless(expiry.iso(edge), now=now, tz=tz)
    assert not expiry.hide_hopeless(expiry.iso(edge + timedelta(seconds=1)), now=now, tz=tz)


def test_hide_hopeless_for_47_30_before_the_next_tick():
    now = datetime(2026, 11, 5, 12, tzinfo=timezone.utc)
    sent = datetime(2026, 11, 6, 0, 6, tzinfo=timezone.utc) - timedelta(hours=47, minutes=30)
    assert expiry.hide_hopeless(expiry.iso(sent), now=now, tz=timezone.utc)


def test_unreadable_sent_is_hopeless_and_due():
    assert expiry.hide_hopeless("", now=NOW, tz=UTC3)
    assert expiry.hide_due("garbage", now=NOW, tz=UTC3)


def test_hide_is_due_from_23_30_of_age():
    now = datetime(2026, 11, 5, 12, tzinfo=timezone.utc)
    sent = now - timedelta(seconds=expiry.HIDE_KEEP_S)
    assert expiry.HIDE_KEEP_S == 23 * 3600 + 30 * 60
    assert expiry.hide_due(expiry.iso(sent), now=now, tz=timezone.utc)
    young = expiry.iso(sent + timedelta(seconds=1))
    assert not expiry.hide_hopeless(young, now=now, tz=timezone.utc)
    assert not expiry.hide_due(young, now=now, tz=timezone.utc)


def test_hide_age_counts_absolute_time_across_the_clock_change():
    """В сутки перевода назад стенные часы показывают на час меньше прошедшего: срок — по прошедшему."""
    tz = ZoneInfo("Europe/Berlin")
    now = datetime(2026, 10, 25, 12, tzinfo=tz)
    sent = (now.astimezone(timezone.utc) - timedelta(seconds=expiry.HIDE_KEEP_S)).astimezone(tz)
    assert sent.utcoffset() != now.utcoffset()                     # между ними часы переводили
    assert expiry.hide_due(expiry.iso(sent), now=now, tz=tz)
    assert not expiry.hide_due(expiry.iso(sent + timedelta(seconds=1)), now=now, tz=tz)
