"""Значение счётчика «на связи» на главной: профили и устройства; нули не выводятся.

Цена ошибки: при одних устройствах без профиля на связи главная пишет «0 профилей, 1 устройство».
"""
from __future__ import annotations

import pytest

from awgbot.render.units import online_value


def test_nobody_is_a_bare_zero():
    assert online_value(0, 0) == "0"


@pytest.mark.parametrize("devices", [1, 2, 5, 21])
def test_devices_without_profiles_are_devices_alone(devices):
    alone = online_value(0, devices)
    assert alone == online_value(1, devices).split(", ", 1)[1], "без профилей — не одни устройства"
    assert not alone.startswith("0"), "ноль профилей выведен"


@pytest.mark.parametrize("profiles, devices", [(1, 1), (1, 2), (2, 2), (5, 7)])
def test_people_on_the_air_are_profiles_then_devices(profiles, devices):
    got = online_value(profiles, devices)
    first, second = got.split(", ")
    assert first.startswith(f"{profiles} ") and second == online_value(0, devices)
