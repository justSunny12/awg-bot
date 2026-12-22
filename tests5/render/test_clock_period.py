"""Период со временем конца в часах показа: год — у обеих границ, когда годы разные, и ни у одной, когда год один и
текущий; год границы — в поясе показа, а не хранения.

Цена ошибки: «15.09 → 15.09.27» читается как ошибка, а под Новый год граница получает чужой год.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock

TZ = timezone(timedelta(hours=5))
CLOCK = Clock(TZ, datetime(2026, 9, 15, 12, 0, tzinfo=TZ))


@pytest.mark.parametrize("start, end, want", [
    ("2026-09-15T18:00:00+05:00", "2026-10-15T18:00:00+05:00", "15.09 → 15.10 18:00 (UTC+5)"),
    ("2026-09-15T18:00:00+05:00", "2027-09-15T18:00:00+05:00", "15.09.26 → 15.09.27 18:00 (UTC+5)"),
    ("2025-09-10T18:00:00+05:00", "2026-09-10T18:00:00+05:00", "10.09.25 → 10.09.26 18:00 (UTC+5)"),
    # 31.12 22:00 хранения (UTC+3) — уже 01.01 в поясе показа
    ("2026-12-31T22:00:00+03:00", "2027-01-31T22:00:00+03:00", "01.01.27 → 01.02.27 00:00 (UTC+5)"),
])
def test_the_year_stands_at_both_ends_when_the_years_differ(start, end, want):
    assert CLOCK.period(Moment(start), Moment(end)) == want
