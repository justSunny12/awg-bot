"""Карантин: чужой пир конфига — запись служебного профиля; дальше обычная запись (перевод, снятие).

Цена ошибки: пир, которого сервер не заводил, работает невидимо для администратора; его нельзя
передать в профиль или удалить из карточки; сверка заводит его второй раз поверх устройства с тем же
адресом; серверу приписывается закрытый ключ, которого у него нет, — и выдаётся нерабочий конфиг.
"""
from __future__ import annotations

from ..users._make import key
from ._make import MAIN

PUB, PSK2 = key(0x41), key(0x42)


def _found(w, address="192.0.2.77"):
    w.wires.foreign(PUB, address)
    return w.devices.quarantine(PUB, PSK2, address, MAIN)


def test_a_foreign_peer_becomes_a_keyless_unnamed_record_of_the_service_profile(w):
    d = _found(w)
    assert d is not None
    got = w.devices.get(d)
    assert (got.profile, got.name, got.keyed, got.foreign, got.address, got.iface, got.holder) == \
        (w.users.service(), "", False, True, "192.0.2.77", MAIN, None)
    sec = w.devices.secret(d)
    assert (sec.private_key, sec.public_key, sec.preshared_key) == (None, PUB, PSK2), "серверу приписан чужой ключ"
    assert w.devices.by_pubkey(PUB).id == d


def test_the_record_is_born_on_the_service_profile_for_the_neighbours(w):
    d = _found(w)
    assert [a for _, a in w.life.of("device_born")] == [(d, w.users.service())] * 4


def test_it_is_seen_without_a_profile_and_counted(w):
    assert (w.devices.unassigned(), w.devices.unassigned_count()) == ([], 0)
    d = _found(w)
    assert [x.id for x in w.devices.unassigned()] == [d] and w.devices.unassigned_count() == 1


def test_an_address_held_by_a_device_is_left_to_the_peer_sweep(w):
    w.dev(w.user(700))
    assert w.devices.quarantine(PUB, PSK2, "192.0.2.2", MAIN) is None
    assert w.devices.unassigned_count() == 0


def test_a_key_held_by_a_device_is_left_to_the_peer_sweep(w):
    """Ключ уже за записью — база отказывает уникальностью: записи нет, решает сверка пиров."""
    d = w.dev(w.user(700))
    assert w.devices.quarantine(w.devices.secret(d).public_key, PSK2, "192.0.2.77", MAIN) is None
    assert w.devices.unassigned_count() == 0


def test_moving_it_to_a_profile_keeps_it_keyless(w):
    d = _found(w)
    p = w.user(700)
    moved = w.devices.move(d, p)
    assert moved.donor is None, "у служебного профиля посчитаны места"
    assert moved.device.profile == p and moved.device.keyed is False
    assert w.devices.unassigned() == [] and [x.id for x in w.devices.of_profile(p)] == [d]


def test_removing_it_takes_the_peer_out_of_the_config(w):
    d = _found(w)
    w.devices.remove(d)
    assert PUB not in w.wires.peers[MAIN], "чужой пир остался в конфиге после удаления"
    assert [a for _, a in w.life.of("device_leaving")] == [(d, True)] * 4
    assert w.devices.unassigned_count() == 0


def test_the_service_profile_hands_out_no_seats(w):
    for i in range(3):
        w.wires.foreign(key(0x50 + i), f"192.0.2.{90 + i}")
        w.devices.quarantine(key(0x50 + i), PSK2, f"192.0.2.{90 + i}", MAIN)
    assert w.devices.seats(w.users.service()).free is True and w.devices.unassigned_count() == 3


def test_a_quarantined_address_is_not_given_to_a_new_device(w):
    _found(w, "192.0.2.2")
    assert w.devices.get(w.dev(w.user(700))).address == "192.0.2.3"
