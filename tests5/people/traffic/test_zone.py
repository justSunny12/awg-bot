"""Пояс показа по имени из настроек: база поясов, смещение «UTC±Ч[:ММ]», нераспознанное — пояс хранения.

Цена ошибки: пояс, записанный смещением, не узнан — месяц сбрасывается и сроки считаются по поясу
хранения, на часы раньше или позже полуночи пользователя; нераспознанное имя роняет такт вместо
запасного пояса.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from awgbot.agent.kernel.clock import STORE_TZ
from awgbot.common.clock import show_zone

from ._make import GB, ZONE


@pytest.mark.parametrize("name, offset", [
    ("UTC+5", timedelta(hours=5)),
    ("UTC-3:30", -timedelta(hours=3, minutes=30)),
    ("UTC", timedelta(0)),
    (" UTC+05:00 ", timedelta(hours=5)),
])
def test_an_offset_name_is_its_offset(name, offset):
    at = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)
    assert show_zone(name, STORE_TZ).utcoffset(at) == offset


def test_a_zone_name_is_the_zone_of_the_base():
    assert show_zone(ZONE, STORE_TZ) == ZoneInfo(ZONE)


@pytest.mark.parametrize("name", ["", "Nowhere/Bogus", "UTC+", "+5"])
def test_an_unreadable_name_is_the_fallback(name):
    assert show_zone(name, STORE_TZ) is STORE_TZ


def _closed_device(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.use(d, GB)
    w.traffic.limits_tick()
    w.tick("traffic.month")                               # первый запуск — фиксация месяца
    return d


@pytest.mark.parametrize("tz, reset", [("UTC+5", True), ("Nowhere/Bogus", False)], ids=["offset", "unreadable"])
def test_the_month_boundary_follows_the_named_zone(make, tz, reset):
    """1-е число 00:30 по UTC+5 — 31-е 22:30 по поясу хранения: смещение узнано — месяц новый; имя не
    разобрано — пояс хранения, месяц ещё прежний."""
    w = make(tz=tz)
    d = _closed_device(w)
    w.clock.set(datetime(2026, 2, 1, 0, 30, tzinfo=ZoneInfo(ZONE)))
    w.tick("traffic.month_catchup")
    assert (w.month(d) == (0, 0)) is reset, "граница месяца не в поясе показа из настроек"
