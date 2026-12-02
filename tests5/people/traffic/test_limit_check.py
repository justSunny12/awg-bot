"""Сверка предела устройства до его заведения — то же правило, что у записи предела, без записи.

Цена ошибки: сверка расходится с записью — устройство с пределом заводится и тут же снимается (лишние вызовы
службы хоста) или отказ приходит на предел, который запись приняла бы; сверка что-то пишет.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from ._make import GB


def _profile(w, limit: int = 10 * GB):
    w.admin()
    p = w.user(700)
    if limit:
        with w.as_(1):
            w.traffic.limit_profile_put(p, limit, notify=False)
    return p


def _outcome(call):
    try:
        call()
    except ApiError as e:
        return e.name, dict(e.data)
    return None


def test_a_limit_above_the_profile_is_refused_with_the_profile_limit(w):
    p = _profile(w)
    with pytest.raises(ApiError) as e:
        w.traffic.limit_device_check(p, 10 * GB + 1)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "over_profile")
    assert e.value.data.get("limit") == 10 * GB, "отказ не называет предел профиля"


def test_a_limit_equal_to_the_profile_passes(w):
    p = _profile(w)
    assert w.traffic.limit_device_check(p, 10 * GB) is None


def test_no_limit_passes_under_any_profile_limit(w):
    p = _profile(w, GB)
    assert w.traffic.limit_device_check(p, 0) is None


def test_any_limit_passes_for_a_profile_without_a_limit(w):
    p = _profile(w, 0)
    assert w.traffic.limit_device_check(p, 1000 * GB) is None


@pytest.mark.parametrize("limit", [0, 9 * GB, 10 * GB, 10 * GB + 1, 20 * GB])
def test_the_check_refuses_exactly_where_the_put_refuses(w, limit):
    p = _profile(w)
    d = w.dev(p)
    check = _outcome(lambda: w.traffic.limit_device_check(p, limit))
    with w.as_(700):
        put = _outcome(lambda: w.traffic.limit_device_put(d, limit))
    assert check == put, "сверка и запись предела судят по разным правилам"


def test_the_check_writes_nothing(w):
    p = _profile(w)
    d = w.dev(p)
    w.traffic.limit_device_check(p, 5 * GB)
    assert w.traffic.of_device(d).limit == 0, "сверка записала предел"
    assert w.traffic.month(p).limit == 10 * GB, "сверка тронула предел профиля"
