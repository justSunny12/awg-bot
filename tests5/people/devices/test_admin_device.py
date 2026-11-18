"""Первое устройство администратора — одно за жизнь установки; повтор выдачи в терминале.

Цена ошибки: после кода администратора бот заводит второе «первое устройство», хотя конфигурацию уже
выдали в терминале; повторный вызов установщика плодит устройства; пир не встал — а отметка «выдано»
осталась, и первой конфигурации у администратора не будет никогда; о выдаче уходит событие, которое
некому показывать.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError

from ..users._make import why
from ._make import MAIN


def test_without_the_admin_profile_it_is_refused(w):
    with pytest.raises(ApiError) as e:
        w.devices.admin_device(False)
    assert why(e) == ("failed", "no_profile")


def test_the_first_device_is_made_once_unnamed_on_the_admin_profile(w):
    adm = w.admin(1)
    d = w.devices.admin_device(False)
    assert (d.profile, d.name, d.keyed, d.address) == (adm, "", True, "192.0.2.2")
    assert w.wires.peers[MAIN] == {w.devices.secret(d.id).public_key: "192.0.2.2"}
    with pytest.raises(ApiError) as e:
        w.devices.admin_device(False)
    assert why(e) == ("failed", "issued"), "второе «первое устройство»"
    assert len(w.devices.of_profile(adm)) == 1
    assert w.events("devices").emitted == [], "о первом устройстве выпущено событие"


def test_again_gives_the_same_device_back(w):
    w.admin(1)
    d = w.devices.admin_device(False)
    assert w.devices.admin_device(True) == d, "повтор выдачи в терминале завёл новое устройство"
    assert w.devices.admin_device(True) == d
    assert len(w.wires.peers[MAIN]) == 1


def test_again_after_the_device_was_removed_is_issued(w):
    w.admin(1)
    d = w.devices.admin_device(False)
    w.devices.remove(d.id)
    with pytest.raises(ApiError) as e:
        w.devices.admin_device(True)
    assert why(e) == ("failed", "issued")


def test_an_admin_profile_that_already_has_devices_gets_no_first_device(w):
    """Отметки не было, а устройства у профиля есть (перенос, устройство из бота) — выдано."""
    adm = w.admin(1)
    with w.as_(1):
        w.devices.add(adm, "Laptop")
    for again in (False, True, False):
        with pytest.raises(ApiError) as e:
            w.devices.admin_device(again)
        assert why(e) == ("failed", "issued")
    assert len(w.devices.of_profile(adm)) == 1


def test_a_peer_that_did_not_come_up_takes_the_record_and_the_mark_away(w):
    adm = w.admin(1)
    w.wires.refuse("put")
    with pytest.raises(HostRefused):
        w.devices.admin_device(False)
    assert w.devices.of_profile(adm) == [], "запись первого устройства осталась без пира"
    w.wires.heal("put")
    d = w.devices.admin_device(False)
    assert d.profile == adm, "отметка «выдано» осталась после неудачи — первого устройства не будет"


def test_the_first_device_is_born_for_the_neighbours(w):
    adm = w.admin(1)
    d = w.devices.admin_device(False)
    assert [a for _, a in w.life.of("device_born")] == [(d.id, adm)] * 4

