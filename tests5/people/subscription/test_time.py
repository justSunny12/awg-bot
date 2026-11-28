"""Сдвиг на период подписки — правило модуля: день и неделя по стенным часам пояса показа, месяц и год календарно
там же, остаток — по абсолютному времени.

Цена ошибки: месяц, посчитанный в поясе хранения, кончается у установки в другом поясе не тем числом; через переход
на летнее время срок уезжает на час; сохранённый остаток при продлении длиннеет или короче на час.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.subscription._time import Time

EKB, BERLIN = ZoneInfo("Asia/Yekaterinburg"), ZoneInfo("Europe/Berlin")


def time_in(zone: str) -> Time:
    return Time(Clock(), SimpleNamespace(tz=lambda: zone))    # type: ignore[arg-type]


def test_a_month_is_counted_in_the_show_zone_not_the_store_zone():
    at = datetime(2027, 1, 31, 22, 0, tzinfo=STORE_TZ)        # в поясе показа уже 1 февраля, 00:00
    end = time_in("Asia/Yekaterinburg").shift(at, "month")
    assert end.astimezone(EKB) == datetime(2027, 3, 1, 0, 0, tzinfo=EKB)
    assert end.tzinfo is at.tzinfo


@pytest.mark.parametrize("start, kind, want", [
    (datetime(2027, 1, 31, 10, 0), "month", datetime(2027, 2, 28, 10, 0)),
    (datetime(2028, 1, 31, 10, 0), "month", datetime(2028, 2, 29, 10, 0)),
    (datetime(2028, 2, 29, 10, 0), "year", datetime(2029, 2, 28, 10, 0)),
    (datetime(2027, 12, 15, 10, 0), "month", datetime(2028, 1, 15, 10, 0)),
    (datetime(2027, 3, 27, 12, 0), "day", datetime(2027, 3, 28, 12, 0)),          # через переход на летнее время
    (datetime(2027, 3, 24, 12, 0), "week", datetime(2027, 3, 31, 12, 0)),
])
def test_the_period_ends_at_the_same_wall_time_of_the_show_zone(start, kind, want):
    end = time_in("Europe/Berlin").shift(start.replace(tzinfo=BERLIN), kind)
    assert end.astimezone(BERLIN).replace(tzinfo=None) == want


def test_the_kept_rest_is_added_by_absolute_time():
    at = datetime(2027, 3, 27, 12, 0, tzinfo=BERLIN)
    plain = time_in("Europe/Berlin").shift(at, "day")
    kept = time_in("Europe/Berlin").shift(at, "day", 3600)
    assert kept.timestamp() - plain.timestamp() == 3600
    assert (plain.timestamp() - at.timestamp()) == 23 * 3600, "сутки через переход — 23 часа абсолютного времени"


def test_an_unknown_zone_falls_back_to_the_store_zone():
    at = datetime(2027, 1, 31, 22, 0, tzinfo=STORE_TZ)
    assert time_in("Нет/Такого").shift(at, "month") == datetime(2027, 2, 28, 22, 0, tzinfo=STORE_TZ)


def test_an_unknown_period_is_refused():
    with pytest.raises(ValueError):
        time_in("UTC").shift(datetime(2027, 1, 1, tzinfo=STORE_TZ), "fortnight")
