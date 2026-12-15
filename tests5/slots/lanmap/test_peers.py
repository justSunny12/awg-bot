"""Связь подсетей (`peers`, `peer_nets`, `Lan.peer_nets`, `Lan.peer_links`): только пригодные слоты с VPN-транзитом и
не меньше двух; адреса соседа — в его префиксе пространства; выключенное пространство, слот без транзита и шлюз
другой линии — причиной; подсети соседей уходят шлюзу в `AllowedIPs` шлюзовой стороны линка (`SlotLink.peer_lan_nets`).

Цена ошибки: шлюзы без VPN-транзита получают чужие подсети и маршрут в никуда; шлюз чужой линии числится соседом —
трафик к нему уходит в линк, где его никто не примет; правка подсетей одного шлюза не доходит до соседей, и сеть
за ним не видна из соседней локальной сети; при выключенном пространстве соседям уходят адреса, которых нет.
"""
from __future__ import annotations

import ipaddress
import typing

import pytest

from awgbot.agent.slots import model as m
from awgbot.proto.errors import ApiError

from .._make import link_name, why
from ._make import prefix, twin


def _inside(nets, n: int) -> bool:
    p = ipaddress.IPv4Network(prefix(n))
    return bool(nets) and all(ipaddress.IPv4Network(str(x)).subnet_of(p) for x in nets)


def _three(w, *, t1=True, t2=True, t3=False):
    w.usable_slot(1, lan=["192.168.1.0/24"], lan_mode=t1)
    w.usable_slot(2, lan=["192.168.2.0/24"], lan_mode=t2)
    w.usable_slot(3, lan=["192.168.3.0/24"], lan_mode=t3)
    w.trail.clear()


def test_two_transit_slots_see_each_other(w):
    """Сосед показан адресами в туннеле своих подсетей (его префикс целиком — `Lan.peer_nets`)."""
    _three(w)
    p1 = w.slots.peers(1)
    assert p1.off == "" and [(p.slot, p.twins) for p in p1.peers] == [(2, [twin(2, "192.168.2.0/24")])]
    p2 = w.slots.peers(2)
    assert [(p.slot, p.twins) for p in p2.peers] == [(1, [twin(1, "192.168.1.0/24")])]


def test_a_slot_without_transit_has_no_peers_and_is_no_peer(w):
    _three(w)
    assert w.slots.peers(3) == m.Peers(off="transit", peers=[])
    assert 3 not in [p.slot for p in w.slots.peers(1).peers], "слот без транзита назван соседом"


def test_one_transit_slot_is_too_few(w):
    _three(w, t2=False)
    assert w.slots.peers(1).off == "few"
    assert w.slots.peer_nets() == m.PeerNets(state="few", slots=[])


def test_all_transit_slots_with_their_tunnel_addresses(w):
    _three(w, t3=True)
    got = w.slots.peer_nets()
    assert got.state == "ok"
    assert [(p.slot, p.twins) for p in got.slots] == [(n, [twin(n, f"192.168.{n}.0/24")]) for n in (1, 2, 3)]


def test_a_space_off_turns_the_peer_nets_off(make):
    w = make(settings={"app.routing.lan_space": "10.0.0.0/12"})
    _three(w)
    assert w.slots.peer_nets() == m.PeerNets(state="off", slots=[])
    assert w.slots.peers(1) == m.Peers(off="off", peers=[])
    assert w.slots.lan(1).peer_nets == [], "соседям уходят адреса выключенного пространства"


def test_a_slot_of_another_line_is_not_taken(w):
    w.usable_slot(1, lan=["192.168.1.0/24"], lan_mode=True)
    w.transfer_slot(2, lan=["192.168.2.0/24"], lan_mode=True)
    assert w.slots.peer_nets().state == "few", "шлюз чужой линии посчитан в связи подсетей"
    assert w.slots.peers(1).off == "few"
    assert w.slots.peers(2).off == "line"


def test_the_lan_read_names_the_neighbours(w):
    _three(w, t3=True)
    got = w.slots.lan(1)
    assert sorted(got.peer_links) == [2, 3]
    assert sorted(str(n) for n in got.peer_nets) == [prefix(2), prefix(3)], \
        "подсети соседей в туннеле — не их префиксы целиком"
    assert all(_inside(p.twins, p.slot) for p in w.slots.peers(1).peers)


def test_an_edit_of_the_neighbour_reaches_the_peers(w):
    _three(w)
    before = w.slots.peers(1).peers[0].twins
    with w.admin_acts():
        w.slots.lan_nets(2, "192.168.2.0/24 192.168.9.0/24")
    after = w.slots.peers(1).peers[0].twins
    assert after != before and after == [twin(2, "192.168.2.0/24"), twin(2, "192.168.9.0/24")], \
        "правка подсетей соседа не дошла до связи подсетей"
    assert w.slots.lan(1).peer_nets == [prefix(2)], "правка подсетей соседа сдвинула его префикс в конфиге линка"


def test_switching_transit_on_brings_the_slot_into_the_peer_nets(w):
    _three(w, t2=False)
    with w.admin_acts():
        w.slots.lan_mode(2, True)
    assert w.slots.peer_nets().state == "ok"
    assert [p.slot for p in w.slots.peers(1).peers] == [2]


def test_the_adopted_link_carries_the_neighbour_nets(w):
    """Подсети соседей — в `AllowedIPs` шлюзовой стороны линка: тот же перечень, что `Lan.peer_nets`."""
    _three(w)
    w.low.peers.reset("live_addrs").answer_with(
        "live_addrs", lambda iface: [] if iface == link_name(1) else
        [a for h in w.low.heads if h.name == iface for a in h.addrs])
    w.tick("slots.links")
    got = [a["link"] for a in w.trail.of("link.slot_put") if a["step"] == "adopt"]
    assert [str(l.iface) for l in got] == [link_name(1)]
    assert {str(n) for n in got[0].peer_lan_nets} == {str(n) for n in w.slots.lan(1).peer_nets}
    assert got[0].peer_lan_nets, "у слота с транзитом и соседом линк принят без подсетей соседа"


def test_a_link_of_a_slot_without_transit_carries_no_neighbour_nets(w):
    _three(w)
    w.low.peers.reset("live_addrs").answer_with(
        "live_addrs", lambda iface: [] if iface == link_name(3) else
        [a for h in w.low.heads if h.name == iface for a in h.addrs])
    w.tick("slots.links")
    got = [a["link"] for a in w.trail.of("link.slot_put") if a["step"] == "adopt"]
    assert [tuple(l.peer_lan_nets) for l in got] == [()], "слоту без транзита ушли подсети соседей"


def test_the_peers_of_a_missing_slot_are_refused(w):
    _three(w)
    with pytest.raises(ApiError) as e:
        w.slots.peers(8)
    assert why(e) == ("failed", m.NO_SLOT)


def test_the_link_of_subnets_has_no_switch_only_transit_on_two_slots(w):
    """Связь подсетей без выключателя: соседи есть, как только VPN-транзит включён хотя бы у двух пригодных слотов;
    среди причин, почему её нет, настройки нет, и выключателя среди объявлений модуля тоже нет."""
    _three(w, t3=False)
    assert [p.slot for p in w.slots.peers(1).peers] == [2]
    assert w.slots.peers(3).off == "transit"
    assert set(typing.get_args(m.PeersOff)) == {"", "off", "transit", "few", "line"}
    assert not [d.key for d in m.SETTINGS if d.limits.kind == "bool"], "у слотов появился выключатель"
