"""Чтения, которым из локальных сетей слота нужны только адреса в туннеле или префиксы соседей, не собирают
весь `Lan`: службы слота и соседей (`snapshot.svc`), адреса в туннеле в слове `role` (`channel.deliver`).

Цена ошибки: `Lan` спрашивает у службы хоста резолвер пользователей (файл и `systemctl show`) — на каждый присланный
список служб, на каждого соседа при раздаче и на каждое открытие канала шлюза, ради поля, которого чтению не нужно.
"""
from __future__ import annotations

from awgbot.agent.slots.channel import deliver
from awgbot.agent.slots.snapshot import svc

LAN1, LAN2 = "192.168.50.0/24", "192.168.60.0/24"


def _two(w):
    w.usable_slot(1, lan=[LAN1], lan_mode=True)
    w.usable_slot(2, lan=[LAN2], lan_mode=True)
    w.slots.lan(1)                                       # подставной резолвер программируется первым чтением `Lan`
    return w.built.api._ctx


def _users(w) -> int:
    return len(w.low.resolver.calls_of("users"))


def test_the_tunnel_addresses_of_a_slot_do_not_read_the_users_resolver(w):
    ctx = _two(w)
    before = _users(w)
    got = svc.twins(ctx, 1)
    virtual = deliver._virtual(ctx, 1)
    assert _users(w) == before, "адреса в туннеле слота читали резолвер пользователей"
    want = w.slots.lan(1).twins
    assert got == list(want) and got, got
    assert virtual == [str(t.twin) for t in want]


def test_the_nets_issued_to_a_neighbour_do_not_read_the_users_resolver(w):
    ctx = _two(w)
    before = _users(w)
    with ctx.store.snapshot():
        nets, _applied = svc.issued(ctx, ctx.store.rows.get(2))
    assert _users(w) == before, "подсети, выданные слоту, читали резолвер пользователей"
    assert nets == [str(n) for n in w.slots.lan(2).peer_nets] and nets, nets
