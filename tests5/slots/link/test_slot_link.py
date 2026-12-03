"""Линк слота, каким его называют службе хоста: один сборщик (`_keylink.slot_link`) у приёма и снятия линка,
сопряжения и смены ключей — одни правила формы строки слота, адреса сервера и периода поддержания связи.

Цена ошибки: при битом `keepalive` приём линка молча идёт с умолчанием, а смена ключей и выдача команды падают
отказом службы хоста; строка слота из восстановленной копии с переводом строки в подсети доходит до конфига AWG
лишней строкой у тех частей, что её не сверяют.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.agent.slots import _keylink
from awgbot.agent.slots.link import slotlink
from awgbot.proto.errors import ApiError


def _ctx(*, host: object = None, keepalive: object = "25", nets: object = ("10.241.0.0/16",)):
    def peer_lan_nets(_slot):
        if isinstance(nets, Exception):
            raise nets
        return list(nets)
    return SimpleNamespace(configs=SimpleNamespace(own_host=lambda: host, keepalive=lambda: keepalive),
                           peers=SimpleNamespace(ifaces=lambda: []),
                           parts=SimpleNamespace(lan=SimpleNamespace(peer_lan_nets=peer_lan_nets)))


def test_the_link_package_keeps_only_the_sides_of_the_link():
    assert slotlink.__all__ == ["sides"]
    assert not hasattr(slotlink, "slot_link"), "второй сборщик линка слота остался"


@pytest.mark.parametrize("peers", [False, True])
def test_a_keepalive_out_of_form_is_left_to_the_host_default_on_every_path(peers):
    got = _keylink.slot_link(_ctx(keepalive="25\n[Peer]"), 1, "awglink", 443, "10.99.99.0/30", peers=peers)
    assert got.keepalive is None
    assert _keylink.slot_link(_ctx(keepalive=" 25-35 "), 1, "awglink", 443, "10.99.99.0/30",
                              peers=peers).keepalive == "25-35"


def test_a_server_name_longer_than_a_host_name_is_left_to_the_host():
    assert _keylink.slot_link(_ctx(host="a" * 254), 1, "awglink", 443, "10.99.99.0/30").endpoint_host is None
    assert _keylink.slot_link(_ctx(host=" vpn.example.org "), 1, "awglink", 443,
                              "10.99.99.0/30").endpoint_host == "vpn.example.org"


@pytest.mark.parametrize("iface, port, cidr", [
    ("awglink\n", 443, "10.99.99.0/30"),
    ("awg link", 443, "10.99.99.0/30"),
    ("awglink", 0, "10.99.99.0/30"),
    ("awglink", 65536, "10.99.99.0/30"),
    ("awglink", 443, "10.99.99.0/30\nPostUp = x"),
    ("awglink", 443, "10.99.99.1/30"),
    ("awglink", 443, "10.99.99.0/31"),
])
@pytest.mark.parametrize("peers", [False, True])
def test_a_slot_row_out_of_form_never_reaches_the_host(iface, port, cidr, peers):
    with pytest.raises(ApiError) as e:
        _keylink.slot_link(_ctx(), 3, iface, port, cidr, peers=peers)
    assert (e.value.name, e.value.data) == ("invalid", {"why": "slot_row", "slot": 3})


def test_the_neighbours_come_read_by_the_caller_or_read_here_or_not_at_all():
    ctx = _ctx(nets=("10.241.0.0/16", "10.241.0.0/16", "10.242.0.0/16"))
    assert _keylink.slot_link(ctx, 1, "awglink", 443, "10.99.99.0/30").peer_lan_nets == ()
    assert _keylink.slot_link(ctx, 1, "awglink", 443, "10.99.99.0/30",
                              peers=True).peer_lan_nets == ("10.241.0.0/16", "10.242.0.0/16")
    assert _keylink.slot_link(ctx, 1, "awglink", 443, "10.99.99.0/30",
                              nets=["10.243.0.0/16"]).peer_lan_nets == ("10.243.0.0/16",)


def test_unread_neighbours_leave_the_rekey_link_without_them():
    got = _keylink.slot_link(_ctx(nets=ApiError("unavailable", {})), 1, "awglink", 443, "10.99.99.0/30", peers=True)
    assert got.peer_lan_nets == ()
