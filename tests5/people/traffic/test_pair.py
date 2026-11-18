"""Пара переезда у трафика: предел на обеих записях, двойник рождается с пределом, расход пары не пропадает
ни на финале, ни на отмене.

Цена ошибки: двойник рождается без предела — после финала устройство остаётся без предела до правки
администратором; предел, поставленный в окне, ложится на одну запись — сумма пары его обходит; финал
снимает первую запись с её расходом — половина месяца пропадает в пользу нарушителя предела; явное
слияние перед финалом складывает расход дважды.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from ..devices._make import NEXT
from ._make import GB


def _pair(w, limit: int = 0):
    """Устройство владельца 700 в окне переезда (двойник родился сразу) с пределом `limit`."""
    w.wires.window()
    w.window.open()
    w.wg.moving = True
    p = w.user(700)
    added = w.dev(p)                                       # в окне `add` отвечает двойником
    pair = w.devices.pair(added)
    assert len(pair) == 2, "двойник не родился — тест ничего не проверяет"
    first = next(x.id for x in pair if x.twin_of is None)
    twin = next(x.id for x in pair if x.twin_of is not None)
    if limit:
        with w.as_(700):
            w.traffic.limit_device_put(first, limit)
    return p, first, twin


def _used(w, d, twin, rx_d: int, rx_twin: int) -> None:
    """Расход записей пары между двумя опросами."""
    w.counters(d, 0, 0)
    w.wg.put(w.pub(twin), 0, 0, iface=NEXT)
    w.poll()
    w.counters(d, rx_d, 0)
    w.wg.put(w.pub(twin), rx_twin, 0, iface=NEXT)
    w.poll()


def test_a_limit_put_in_the_window_lies_on_both_records(w):
    _, d, twin = _pair(w, GB)
    assert w.traffic.of_device(d).limit == GB and w.traffic.of_device(twin).limit == GB


def test_the_pair_is_judged_by_its_sum_against_its_one_limit(w):
    _, d, twin = _pair(w, GB)
    _used(w, d, twin, 600 * 1024 ** 2, 600 * 1024 ** 2)
    w.traffic.limits_tick()
    assert "traffic_device" in w.reasons(d), "сумма пары обошла предел устройства"


def test_a_twin_is_born_with_the_limit_of_its_first_record(w):
    w.wires.window()
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    twin = w.devices.twin_add(d, NEXT)
    assert twin != d
    w.devices.twin_keep(d)
    assert w.traffic.of_device(twin).limit == GB, "после финала предел устройства пропал вместе с первой записью"


def test_the_final_keeps_the_usage_of_the_pair_on_the_twin(w):
    _, d, twin = _pair(w)
    _used(w, d, twin, 100, 50)
    w.devices.twin_keep(d)
    u = w.traffic.of_device(twin)
    assert (u.month.rx, u.period.rx) == (150, 150), "финал унёс расход первой записи"
    with pytest.raises(ApiError):
        w.traffic.of_device(d)


def test_the_cancel_keeps_the_usage_of_the_pair_on_the_first_record(w):
    _, d, twin = _pair(w)
    _used(w, d, twin, 100, 50)
    w.devices.twin_drop(d)
    u = w.traffic.of_device(d)
    assert (u.month.rx, u.period.rx) == (150, 150), "отмена унесла расход двойника"


def test_an_explicit_merge_before_the_final_does_not_count_twice(w):
    _, d, twin = _pair(w)
    _used(w, d, twin, 100, 50)
    w.traffic.merge(d, twin)
    w.devices.twin_keep(d)
    assert w.traffic.of_device(twin).month.rx == 150, "явное слияние и финал сложили расход дважды"


def test_the_pair_merge_goes_to_the_pair_journal(w):
    _, d, twin = _pair(w)
    _used(w, d, twin, 100, 50)
    w.devices.twin_keep(d)
    assert [(c["source"], c["target"]) for c in w.replica.calls_of("merged")] == [(d, twin)]
