"""Пара переезда у routing: двойник рождается с переключателем исходной записи, финал оставляет решение
двойника, отмена — исходной (исполнение `devices.Lifecycle`).

Цена ошибки: после переезда устройство, на котором человек выключил доступ через шлюзы, снова размечается (или
включённое гаснет) — решение человека теряется молча; финал или отмена оставляют строку ушедшей записи, и её адрес,
выданный новому устройству, размечается чужим решением.
"""
from __future__ import annotations

import pytest

from awgbot.agent.routing.model import DeviceSwitch
from awgbot.proto.errors import ApiError
from tests5.people.devices._make import NEXT

from ._make import ON, World


def _source(w: World, on: bool) -> tuple[int, int]:
    """Устройство разрешённого владельца с переключателем `on` (строка записана сверкой), окно переезда открыто."""
    w.admin(1)
    p = w.user(700)
    d = w.dev(p, as_=700)
    w.allow(p)
    with w.as_(700):
        w.rt.subject_put(p, [DeviceSwitch(device=d, on=on)])
    w.tick("routing.sync")
    w.wires.window()
    w.window.open()
    return p, d


@pytest.mark.parametrize("on", [False, True])
def test_a_twin_is_born_with_the_switch_of_its_source(make, on):
    w = make(settings=dict(ON))
    _p, d = _source(w, on)
    twin = w.devices.twin_add(d, NEXT)
    assert twin != d
    assert w.rt.device(twin).on is on, "двойник родился не с решением исходной записи"
    w.tick("routing.sync")
    assert w.rt.device(twin).on is on, "сверка переписала решение двойника"


def test_the_final_keeps_the_switch_of_the_twin_and_drops_the_source_row(make):
    w = make(settings=dict(ON))
    p, d = _source(w, False)
    twin = w.devices.twin_add(d, NEXT)
    assert w.devices.twin_keep(d) is True
    assert w.rt.device(twin).on is False, "финал потерял решение"
    with pytest.raises(ApiError) as e:
        w.rt.device(d)
    assert e.value.data.get("why") == "no_device"
    assert [s.device for s in w.rt.subject(p).devices] == [twin]


def test_a_twin_leaving_alone_keeps_the_switch_of_the_source_and_drops_its_row(make):
    """Двойник уходит один (`devices.forget` — запись без пира): строка переключателя уходит только его."""
    w = make(settings=dict(ON))
    p, d = _source(w, False)
    twin = w.devices.twin_add(d, NEXT)
    with w.as_(700):
        w.rt.subject_put(p, [DeviceSwitch(device=d, on=True)])     # в окне — вместе с двойником
    assert (w.rt.device(d).on, w.rt.device(twin).on) == (True, True), "переключатель пары разошёлся"
    assert w.devices.forget(twin) is not None
    assert w.rt.device(d).on is True, "уход двойника потерял решение исходной записи"
    with pytest.raises(ApiError) as e:
        w.rt.device(twin)
    assert e.value.data.get("why") == "no_device"
