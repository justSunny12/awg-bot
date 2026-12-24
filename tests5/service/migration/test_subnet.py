"""Подсеть второго интерфейса: названная человеком годится только частная /24, не пересекающая занятого; своя
подсеть агента — по тем же правилам занятости, перебором шире, если «следующая после основной» занята.

Цена ошибки: окно переезда встаёт в публичную подсеть (туннель уводит чужие адреса интернета) или поверх
локальной сети за шлюзом, линка, резолвера администратора, адресов в туннеле — у людей пропадает доступ к локальной
сети, линк шлюза рвётся, а экран не может сказать, чем занята подсеть.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.peers.model import Head, Iface
from awgbot.agent.slots.model import Slot
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.core.iface.model import LinkAddrs
from awgbot.proto.errors import ApiError, HostRefusal
from awgbot.proto.types import Addr4, Net4
from tests5.kit import refused

from ._make import MAIN, moment


def _prepare(w, subnet: str = ""):
    with w.admin_as():
        return w.migration.prepare(None, subnet)


def _refused(w, subnet: str = "") -> ApiError:
    with w.admin_as():
        return refused(w.migration.prepare, None, subnet)


def _defined(w) -> list[str]:
    return [c["subnet_prefix"] for c in w.peers.api.calls_of("iface_define")]


def _main(w, prefix: str) -> None:
    w.peers.api.reset("ifaces").answer("ifaces", [Iface(name=MAIN, role="main", subnet=Net4(f"{prefix}.0/24"),  # type: ignore[arg-type]
                                                        port=51820, declared=None)])


def _conf(w, name: str, *addrs: str, joining: bool = False) -> None:
    w.peers.confs[name] = Head(name=name, port=None, table_off=True, joining=joining, addrs=addrs)  # type: ignore[arg-type]


def _slot(n: int, link: str = "", lans: tuple[str, ...] = ()) -> Slot:
    return Slot(id=n, device=100 + n, name=f"Phone{n}", label="", link=link or f"gwl{n}", lan_mode=False,  # type: ignore[arg-type]
                lan_subnets=[Net4(x) for x in lans], replacing=False, usable=True, created_at=moment())


def _snap(lans: str = "", addr: str | None = None) -> Snapshot:
    return Snapshot(bundle={"lan_subnets": lans}, link_contract=None, mark_status=None, agent_version=None,
                    awg_generation=None, cfg=None, peer_nets=None, egress_ok=None, lan_addr=addr, boot_id=None,
                    ts=None, rev=None, srv_ep=None)


def _slots(w, *slots: Slot, snaps: dict[int, Snapshot] | None = None) -> None:
    w.slots.reset("list").answer("list", list(slots))
    w.slots.reset("snapshot").answer_with("snapshot", lambda slot: (snaps or {}).get(int(slot)))


# ── диапазоны ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("prefix", ["10.0.0", "10.1.2", "172.16.0", "172.31.255", "192.168.0", "192.168.255"])
def test_a_private_subnet_is_taken_as_named(w, prefix):
    assert _prepare(w, prefix).subnet_prefix == prefix and _defined(w) == [prefix]


@pytest.mark.parametrize("prefix", ["172.15.255", "172.32.0", "192.167.1", "192.169.1", "11.0.0", "9.255.255",
                                    "127.0.0", "224.1.1", "8.8.8", "203.0.113", "0.0.0", "255.255.255",
                                    "999.1.1", "10.8", "a.b.c"])
def test_a_subnet_outside_the_private_ranges_is_refused_with_its_reason(w, prefix):
    e = _refused(w, prefix)
    assert (e.name, e.data.get("why"), e.data.get("subnet")) == ("failed", "subnet", "private")
    assert _defined(w) == []


def test_leading_zeros_name_the_same_octets(w):
    assert _prepare(w, "010.001.002").subnet_prefix == "10.1.2"


# ── пересечение с занятым ────────────────────────────────────────────────────

def _by(e: ApiError) -> tuple:
    return e.data.get("why"), e.data.get("subnet"), e.data.get("by"), e.data.get("name"), e.data.get("slot")


def test_the_subnet_of_the_main_interface_is_taken_by_it(w):
    _main(w, "10.8.1")
    assert _by(_refused(w, "10.8.1")) == ("subnet", "taken", "iface", MAIN, None)


def test_a_config_wider_than_24_takes_every_24_inside(w):
    _conf(w, "wgx", "10.20.0.1/16")
    assert _by(_refused(w, "10.20.5")) == ("subnet", "taken", "iface", "wgx", None)


def test_a_gateway_link_narrower_than_24_takes_its_24(w):
    _conf(w, "gwl1", "10.30.0.5/30")
    _slots(w, _slot(1))
    assert _by(_refused(w, "10.30.0")) == ("subnet", "taken", "link", "Phone1", 1)


def test_a_pairing_link_without_a_slot_is_named_by_its_interface(w):
    _conf(w, "gwj", "10.31.0.1/30", joining=True)
    assert _by(_refused(w, "10.31.0")) == ("subnet", "taken", "link", "gwj", None)


def test_a_local_network_of_a_slot_wider_than_24_takes_it(w):
    _slots(w, _slot(1, lans=("192.168.0.0/22",)))
    assert _by(_refused(w, "192.168.2")) == ("subnet", "taken", "lan", "Phone1", 1)


def test_a_local_network_named_by_the_gateway_takes_it(w):
    _slots(w, _slot(1), _slot(2), snaps={2: _snap("192.168.10.0/24 192.168.20.0/23")})
    assert _by(_refused(w, "192.168.21")) == ("subnet", "taken", "lan", "Phone2", 2)


def test_the_gateway_address_in_its_local_network_takes_its_24(w):
    _slots(w, _slot(3), snaps={3: _snap("", "172.20.3.7")})
    assert _by(_refused(w, "172.20.3")) == ("subnet", "taken", "lan", "Phone3", 3)


def _host(w, **links: tuple[str, ...]) -> None:
    w.host.reset("iface.addrs_all").answer("iface.addrs_all", tuple(
        LinkAddrs(name=n, addrs=a) for n, a in links.items()))  # type: ignore[arg-type]


def test_a_private_network_on_the_external_interface_takes_its_24s(w):
    _host(w, eth0=("10.0.5.10/16",))
    assert _by(_refused(w, "10.0.7")) == ("subnet", "taken", "host", "eth0", None)


def test_a_container_bridge_takes_every_24_inside(w):
    _host(w, eth0=("203.0.113.10/24",), docker0=("172.17.0.1/16",))
    assert _by(_refused(w, "172.17.3")) == ("subnet", "taken", "host", "docker0", None)


def test_a_32_on_the_external_interface_takes_its_24(w):
    _host(w, eth0=("10.50.0.7/32",))
    assert _by(_refused(w, "10.50.0")) == ("subnet", "taken", "host", "eth0", None)


def test_the_loopback_takes_nothing(w):
    _host(w, lo=("127.0.0.1/8", "10.60.0.1/32"))
    assert _prepare(w, "10.60.0").subnet_prefix == "10.60.0"


def test_an_awg_interface_is_named_as_itself_not_as_the_host(w):
    _main(w, "10.8.1")
    _host(w, awg0=("10.8.1.1/24",))
    assert _by(_refused(w, "10.8.1")) == ("subnet", "taken", "iface", MAIN, None)


def test_the_own_subnet_skips_a_network_of_the_host(w):
    _main(w, "10.8.1")
    _host(w, docker0=("10.9.0.1/16",))
    assert _prepare(w).subnet_prefix == "10.10.1"


def test_the_admin_resolver_address_takes_its_24(w):
    w.resolver.reset("admin_addr").answer("admin_addr", Addr4("10.99.1.53"))
    assert _by(_refused(w, "10.99.1")) == ("subnet", "taken", "resolver", None, None)


def test_the_default_admin_resolver_is_named_before_the_space_around_it(w):
    assert _by(_refused(w, "10.255.53")) == ("subnet", "taken", "resolver", None, None)


def test_the_tunnel_space_of_local_networks_takes_every_24_inside(w):
    assert _by(_refused(w, "10.241.0")) == ("subnet", "taken", "space", None, None)


def test_a_switched_off_space_takes_nothing(w):
    w.slots.reset("lan_space").answer("lan_space", None)
    assert _prepare(w, "10.241.0").subnet_prefix == "10.241.0"


def test_a_free_neighbour_of_taken_nets_is_taken(w):
    _conf(w, "gwl1", "10.30.0.5/30")
    _slots(w, _slot(1, lans=("10.30.2.0/24",)))
    assert _prepare(w, "10.30.1").subnet_prefix == "10.30.1"


# ── своя подсеть ─────────────────────────────────────────────────────────────

def test_the_own_subnet_is_still_the_next_after_the_main(w):
    _main(w, "10.8.1")
    assert _prepare(w).subnet_prefix == "10.9.1"


def test_the_own_subnet_skips_a_local_network_of_a_gateway(w):
    _main(w, "10.8.1")
    _slots(w, _slot(1, lans=("10.9.0.0/16",)))
    assert _prepare(w).subnet_prefix == "10.10.1"


def test_the_own_subnet_skips_the_tunnel_space(w):
    _main(w, "10.239.1")
    assert _prepare(w).subnet_prefix == "10.239.2"


def test_the_own_subnet_searches_wider_when_every_next_is_taken(w):
    _main(w, "10.8.1")
    _conf(w, "wgx", "10.0.0.1/11")
    assert _prepare(w).subnet_prefix == "10.32.0"


@pytest.mark.parametrize("main, got", [("192.168.1", "192.168.2"), ("172.31.5", "172.31.6")])
def test_the_own_subnet_never_leaves_the_private_ranges(w, main, got):
    _main(w, main)
    assert _prepare(w).subnet_prefix == got


def test_the_own_subnet_of_a_public_main_is_private(w):
    assert _prepare(w).subnet_prefix == "10.0.0"


def test_the_own_subnet_wraps_inside_the_range_of_the_main_and_then_tries_the_others(w):
    _main(w, "192.168.255")
    _conf(w, "wgx", "192.168.0.1/17")
    assert _prepare(w).subnet_prefix == "192.168.128"


def test_no_free_private_subnet_at_all_is_the_plain_refusal(w):
    _conf(w, "wgx", "10.0.0.1/8", "172.16.0.1/12", "192.168.0.1/16")
    e = _refused(w)
    assert (e.data.get("why"), "subnet" in e.data) == ("subnet", False)


# ── источник не прочитан ─────────────────────────────────────────────────────

def _silent() -> HostRefused:
    return HostRefused(HostRefusal(op="iface.heads", code="unavailable", why="io"))


@pytest.mark.parametrize("subnet", ["10.1.2", ""])
def test_unread_configs_refuse_the_prepare_as_unavailable(w, subnet):
    w.peers.api.reset("heads").raises("heads", _silent())
    assert _refused(w, subnet).name == "unavailable" and _defined(w) == []


@pytest.mark.parametrize("subnet", ["10.1.2", ""])
def test_unread_host_addresses_refuse_the_prepare_as_unavailable(w, subnet):
    w.host.reset("iface.addrs_all").refuse("iface.addrs_all", "failed", why="read")
    assert _refused(w, subnet).name == "unavailable" and _defined(w) == []


@pytest.mark.parametrize("subnet", ["10.1.2", ""])
def test_an_unread_source_of_the_taken_refuses_the_prepare_as_is(w, subnet):
    w.slots.reset("list").raises("list", _silent())
    assert _refused(w, subnet).name == "unavailable" and _defined(w) == []
