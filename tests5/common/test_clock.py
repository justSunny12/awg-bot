"""Пояс показа по имени из настроек (`common.clock.show_zone`): смещение вне суток — не отказ.

Цена ошибки: имя «UTC+25» в настройках роняет такт, письмо или ответ бота вместо показа в запасном поясе.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from awgbot.common.clock import show_zone

FALLBACK = timezone(timedelta(hours=3))
AT = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("name", ["UTC+25", "UTC-24", "UTC+24:00", "UTC-30:30"])
def test_an_offset_past_a_day_is_the_fallback(name):
    assert show_zone(name, FALLBACK) is FALLBACK


@pytest.mark.parametrize("name, offset", [("UTC+5", timedelta(hours=5)), ("UTC-23:59", -timedelta(hours=23, minutes=59)),
                                          ("UTC+0", timedelta(0))])
def test_an_offset_within_a_day_is_its_offset(name, offset):
    tz = show_zone(name, FALLBACK)
    assert tz is not FALLBACK and tz.utcoffset(AT) == offset
