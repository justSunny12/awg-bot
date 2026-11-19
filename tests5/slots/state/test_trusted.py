"""Доверенные адреса шлюзов (`slots.md` II.3 `trusted_addresses`, II.5.2 порт `devices.Reserved`, II.12; правило
8): адреса устройств администратора, которые ещё стоят в обвязке хоть одного шлюза по его последнему снимку
(`bundle.admin_ips`); освободившийся адрес не отдаётся другому устройству, пока он здесь; шлюз чужой линии
по-прежнему доверяет адресам последнего снимка; снятый слот больше ничего не держит.

Цена ошибки: адрес снятого устройства администратора получает новое устройство пользователя — и шлюз, ещё не
получивший новый документ, пускает его к своей обвязке и SSH; или наоборот — адреса держатся вечно и пул
пользователей сохнет.
"""
from __future__ import annotations

from ..cfg._make import Sess, knock

ADMIN_IPS = "10.8.0.2 10.8.0.3"


def _snap(w, n, admin_ips, **slot):
    w.usable_slot(n, **slot)
    s = Sess(w, n)
    s.snap(bundle={"admin_ips": admin_ips, "lan_subnets": "", "lan_mode": "0", "resolver": "", "peer_lan_nets": ""})
    s.settle()
    return s


def test_without_snapshots_nothing_is_held(w):
    w.usable_slot(1)
    assert w.slots.trusted_addresses() == []
    assert w.reserved() == set()


def test_the_admin_addresses_of_a_snapshot_are_held(w):
    _snap(w, 1, ADMIN_IPS)
    assert sorted(map(str, w.slots.trusted_addresses())) == ["10.8.0.2", "10.8.0.3"]
    assert {str(a) for a in w.reserved()} == {"10.8.0.2", "10.8.0.3"}, "порт devices.Reserved не видит адресов"


def test_the_addresses_of_all_slots_are_held_once(w):
    _snap(w, 1, ADMIN_IPS)
    _snap(w, 2, "10.8.0.3 10.8.0.4")
    assert sorted(map(str, w.slots.trusted_addresses())) == ["10.8.0.2", "10.8.0.3", "10.8.0.4"]


def test_a_new_snapshot_releases_what_the_gateway_no_longer_holds(w):
    s = _snap(w, 1, ADMIN_IPS)
    s.delta(bundle={"admin_ips": "10.8.0.2", "lan_subnets": "", "lan_mode": "0", "resolver": "",
                    "peer_lan_nets": ""})
    s.settle()
    assert [str(a) for a in w.slots.trusted_addresses()] == ["10.8.0.2"]


def test_junk_in_the_snapshot_is_not_an_address(w):
    """Снимок недоверенный: в доверенные идут только адреса IPv4."""
    _snap(w, 1, "10.8.0.2 not-an-ip 10.8.0.300 ::1")
    assert [str(a) for a in w.slots.trusted_addresses()] == ["10.8.0.2"]


def test_a_gateway_of_another_line_still_holds_its_addresses(w):
    """Шлюз чужой линии по-прежнему доверяет адресам администратора из последнего снимка."""
    s = _snap(w, 1, ADMIN_IPS)
    s.close()
    knock(w, 1)
    assert w.slots.get(1).usable is False
    assert sorted(map(str, w.slots.trusted_addresses())) == ["10.8.0.2", "10.8.0.3"]


def test_a_removed_slot_holds_nothing(w):
    _snap(w, 1, ADMIN_IPS)
    w.usable_slot(2)
    with w.admin_acts():
        w.slots.remove(1)
    assert w.slots.trusted_addresses() == [], "снятый слот держит адреса"
