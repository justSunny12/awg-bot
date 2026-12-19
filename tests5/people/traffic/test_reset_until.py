"""«Закрыт до …» в словах об исчерпании — ближайший назначенный сброс, а не 1-е число.

Цена ошибки: при сбросе не 1-го числа человеку называют день, когда доступ не откроется (или откроется раньше).
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from ._make import GB, ZONE

EXCEEDED = "evt_traffic_quota_exceeded"
LOCAL = ZoneInfo(ZONE)


PLANS = [
    (1, 0, datetime(2026, 2, 1, 0, 0, tzinfo=LOCAL)),     # по умолчанию — 1-е число следующего месяца
    (20, 4, datetime(2026, 1, 20, 4, 0, tzinfo=LOCAL)),   # сброс этого месяца ещё впереди
    (10, 4, datetime(2026, 2, 10, 4, 0, tzinfo=LOCAL)),   # сброс этого месяца прошёл — следующий
]


@pytest.mark.parametrize("day, hour, want", PLANS)
def test_until_is_the_next_planned_reset(make, day, hour, want):
    w = make(settings={"app.scheduler.monthly_reset_day": day, "app.scheduler.monthly_reset_hour": hour})
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.use(d, GB)
    w.poll()
    got, = w.events("traffic").of(EXCEEDED)
    assert w.clock.clock.parse(str(got.fields["until"])) == want, "назван не тот день открытия"


@pytest.mark.parametrize("day, hour, want", PLANS)
def test_the_month_itself_says_when_it_is_reset(make, day, hour, want):
    """Тем же моментом, что в событии, — и тому, чей профиль: настройки сброса пользователю закрыты."""
    w = make(settings={"app.scheduler.monthly_reset_day": day, "app.scheduler.monthly_reset_hour": hour})
    p = w.user(700)
    with w.as_(700):
        got = w.traffic.month(p).resets_at
    assert w.clock.clock.parse(str(got)) == want, "назван не тот день сброса"
    w.clock.set(want)
    after = w.clock.clock.parse(str(w.traffic.month(p).resets_at))
    assert after > want and (after.astimezone(LOCAL).day, after.astimezone(LOCAL).hour) == (day, hour), \
        "наступивший сброс всё ещё назван ближайшим"
