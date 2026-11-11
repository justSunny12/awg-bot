"""Сборка таблицы модулем агента (`agent/firewall/spec`) против прежнего пути
`to_host(build_spec())`: на тех же фикстурах групп тестов прежнего сборщика —
та же `HostSpec`, те же неразрешившиеся и удержанные имена, отказ — там же.

Факты новому пути даёт порт над прежним слоем (`infra/nftguard/sources.py`),
имена он разрешает тем же `nftguard._resolve`, что подменяют группы: так обе
сборки видят один хост и один DNS.

Цена ошибки: поле, разошедшееся при переносе, — правило, которого нет в таблице
(или лишнее), а заметно это станет только после перевода постановки на модуль.
"""
from __future__ import annotations

import pytest

from awgbot.agent.firewall.spec import build as spec
from awgbot.agent.firewall.spec.sources import Facts, Quarantined, Zone
from awgbot.common import config
from awgbot.infra import nftguard
from awgbot.infra.nftguard.sources import Sources
from tests.unit import test_nftguard_pair as pair_group
from tests.unit import test_nftguard_quorum as quorum_group
from tests.unit import test_nftguard_rfpeer as rfpeer_group
from tests.unit.test_nftguard import _Refusing, _admin_dns, _conf, _links, host_mode
from tests.unit.test_nftguard_allow import _dns, rules
from tests.unit.test_nftguard_guest import zone_state
from tests.unit.test_nftguard_guest_rf import zone_state as rf_zone_state
from tests.unit.test_nftguard_pair import awgdir as pair_dir
from tests.unit.test_nftguard_quorum import awgdir as quorum_dir
from tests.unit.test_nftguard_rfpeer import host as rfpeer_host

__all__ = ["host_mode", "rules", "zone_state", "rf_zone_state", "pair_dir", "quorum_dir", "rfpeer_host"]

pytestmark = pytest.mark.unit

ADMIN = ["10.9.1.5", "10.9.1.2", "10.9.1.5", "2001:db8::5", "мусор"]


def _new(admin=(), channel_extra=(), transit_links=(), ssh_allow=None, filter=None) -> spec.Spec:
    src = Sources(admin=lambda: admin, transit=lambda: transit_links, channel_extra=lambda: channel_extra)
    return spec.build(src, ssh_allow, filter, resolve=lambda h: nftguard._resolve(h))


def _same_as(old: nftguard.GuardSpec, **kw) -> spec.Spec:
    """Новый путь с теми же данными из базы, что получил прежний (`old`)."""
    new = _new(**kw)
    assert new.host == nftguard.to_host(old)
    assert (new.unresolved, new.held) == (tuple(old.unresolved), tuple(old.ssh_held))
    return new


def same(admin=(), channel_extra=(), transit_links=(), *, ssh_allow=None, filter=None) -> spec.Spec:
    old = nftguard.build_spec(list(admin), channel_extra, transit_links, ssh_allow=ssh_allow, filter=filter)
    return _same_as(old, admin=admin, channel_extra=channel_extra, transit_links=transit_links,
                    ssh_allow=ssh_allow, filter=filter)


# ── test_nftguard: сервер без пары ───────────────────────────────────────────

def test_whitelist_admin_devices_and_open_ports(host_mode, monkeypatch):
    _conf(monkeypatch, **{"app.firewall.ssh_allow": ["203.0.113.7", "home.example.org", "не адрес!", "2001:db8::/48"],
                          "app.firewall.open_tcp": [8443, "bad", 8443], "app.firewall.open_udp": [5353, 70000]})
    got = same(ADMIN)
    assert got.host.tunnel_admin4 == ("10.9.1.2", "10.9.1.5"), "сценарий собран не так"


@pytest.mark.parametrize("enabled", [True, False], ids=["filter", "nat-only"])
def test_migration_subnet_and_the_two_forms(host_mode, monkeypatch, enabled):
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "awg1")
    monkeypatch.setattr(config, "MIGRATION_SUBNET_PREFIX", "10.10.1")
    _conf(monkeypatch, **{"app.firewall.enabled": enabled, "app.firewall.ssh_allow": ["203.0.113.7"]})
    same(ADMIN)
    same([], filter=False)                                       # снятие фильтра
    same(ADMIN, ssh_allow=["198.51.100.1"], filter=True)         # таблица пробы
    same(ADMIN, ssh_allow=[])


@pytest.mark.parametrize("enabled", [True, False], ids=["filter", "nat-only"])
@pytest.mark.parametrize("transit", [["awglink", "awglink3"], ["awglink"], [], ["awglink", "awglink9"],
                                     ["awglink3", "awglink", "awglink3"]])
def test_transit_between_links(host_mode, monkeypatch, enabled, transit):
    monkeypatch.setattr(nftguard, "link_ifaces", lambda: ["awglink", "awglink2", "awglink3"])
    _conf(monkeypatch, **{"app.firewall.enabled": enabled})
    same(ADMIN, transit_links=transit)


def test_gateway_interface_lan_space_and_tunnel_nets(host_mode, monkeypatch):
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    _conf(monkeypatch, **{"app.firewall.ssh_allow": ["203.0.113.7"]})
    same(ADMIN)
    monkeypatch.setattr(config, "ROUTING_LAN_SPACE", "10.32.0.0/12")
    same(ADMIN)
    monkeypatch.setattr(nftguard, "tunnel_nets", lambda: [])
    same([])


@pytest.mark.parametrize("extra", [(), (8788,), (8787, 8788, 0)])
def test_the_channel_rule_and_old_channel_ports(host_mode, monkeypatch, tmp_path, extra):
    _links(monkeypatch, tmp_path, awglink="[Interface]\nTable = off\nAddress = 10.99.99.1/30\n",
           awglink2="[Interface]\nTable = off\nAddress = 10.99.99.5/30\n",
           awg1="[Interface]\nAddress = 10.9.1.1/24\n")
    _conf(monkeypatch, **{"app.routing.link_channel_port": 8787})
    got = same(ADMIN, channel_extra=extra)
    assert got.host.link_peers4 == ("10.99.99.2", "10.99.99.6"), "сценарий собран не так"


def test_quarantined_links_and_the_reserve_link_sides(host_mode, monkeypatch, tmp_path):
    """Линк сопряжения (штамп в конфиге) и стороны линков шлюзов основы у
    хоста резерва (их порты — во входе)."""
    from awgbot.infra import rsvzone
    from awgbot.infra.nftguard import collect
    _links(monkeypatch, tmp_path, awglink="[Interface]\nTable = off\nAddress = 10.99.99.1/30\n",
           awglink2=f"{collect.JOIN_STAMP}DUMMY\n[Interface]\nTable = off\nAddress = 10.99.99.5/30\n",
           awglink3=f"{collect.JOIN_STAMP}DUMMY\n[Interface]\nTable = off\n")
    sides = rsvzone.links_dir(config.DATA_DIR)
    sides.mkdir(parents=True, exist_ok=True)
    (sides / "awglink7.conf").write_text("[Interface]\nListenPort = 47130\n", encoding="utf-8")
    (sides / "awglink8.conf").write_text("[Interface]\nListenPort = 99999\n", encoding="utf-8")
    for enabled in (True, False):
        _conf(monkeypatch, **{"app.firewall.enabled": enabled})
        got = same(ADMIN, transit_links=["awglink", "awglink2"]).host
        assert got.quarantine_ifs == ("awglink2", "awglink3") and len(got.quarantine_pairs) == 1, \
            "сценарий собран не так"
        assert 47130 in got.udp_ports, "сценарий собран не так"


def test_without_links_there_is_no_channel(host_mode, monkeypatch, tmp_path):
    _links(monkeypatch, tmp_path)
    _conf(monkeypatch)
    same(ADMIN, channel_extra=(8788,))


@pytest.mark.parametrize("installed", [True, False])
def test_the_admin_resolver(host_mode, monkeypatch, tmp_path, installed):
    _admin_dns(monkeypatch, tmp_path, installed=installed)
    _conf(monkeypatch)
    same(ADMIN)
    _conf(monkeypatch, **{"app.client_config.admin_dns": "10.255.9.9"})
    same(ADMIN)


def test_private_destinations_and_the_wan(host_mode, monkeypatch):
    monkeypatch.setattr(nftguard, "wan_ifaces", lambda: ["eth0", "ens3"])
    monkeypatch.setattr(nftguard, "link_ifaces", lambda: ["awglink"])
    for enabled in (True, False):
        _conf(monkeypatch, **{"app.firewall.enabled": enabled})
        same(ADMIN)


@pytest.mark.parametrize("name, data", [("unavailable", {"why": "absent"}), ("timeout", {"op": "route.default_devs"}),
                                        ("busy", {"why": "pool"})])
def test_a_silent_host_service_refuses_both_builds(host_mode, monkeypatch, name, data):
    from awgbot.infra import coreclient
    from awgbot.infra.nftguard import collect
    monkeypatch.setattr(nftguard, "wan_ifaces", collect.wan_ifaces)
    _conf(monkeypatch)
    coreclient.use(_Refusing(name, data))
    try:
        with pytest.raises(nftguard.GuardError):
            nftguard.build_spec(ADMIN)
        with pytest.raises(nftguard.GuardError):
            _new(ADMIN)
    finally:
        coreclient.use(None)


# ── test_nftguard_allow: список входа и удержание адресов имён ───────────────

def test_a_name_keeps_its_previous_addresses_when_dns_is_silent(host_mode, rules, monkeypatch):
    _conf(monkeypatch, **{"app.firewall.ssh_allow": ["dyn.example.org", "v6.example.org", "203.0.113.7"]})
    _dns(monkeypatch, {"dyn.example.org": ["203.0.113.9"], "v6.example.org": ["2001:db8::1", "2001:db8::2"]})
    same([])
    rules.write_text(nftguard.render(nftguard.build_spec([])), encoding="utf-8")
    _dns(monkeypatch, {})
    got = same([])
    assert got.held == ("dyn.example.org", "v6.example.org"), "сценарий собран не так"
    _conf(monkeypatch, **{"app.firewall.ssh_allow": ["dyn.example.org"]})       # убранный адрес не удерживается
    same([])


def test_names_without_dns_and_without_a_table(host_mode, rules, monkeypatch):
    _conf(monkeypatch, **{"app.firewall.ssh_allow": ["dyn.nowhere.example"]})
    _dns(monkeypatch, {})
    got = same([])
    assert got.host.ssh_open and got.unresolved == ("dyn.nowhere.example",)
    _conf(monkeypatch, **{"app.firewall.ssh_allow": []})
    same([])


def test_overlapping_entries_are_collapsed_alike(host_mode, rules, monkeypatch):
    _conf(monkeypatch, **{"app.firewall.ssh_allow": ["198.51.100.0/24", "198.51.100.7", "dyn.example.org",
                                                     "203.0.113.0/24", "2001:db8::/48", "2001:db8::5"]})
    _dns(monkeypatch, {"dyn.example.org": ["203.0.113.9"]})
    same([])


# ── test_nftguard_guest и _guest_rf: гостевой экземпляр, РФ-доступ гостя ─────

@pytest.mark.parametrize("state", [
    dict(phase="serving", port="45877", zone_cidr="169.254.77.0/30", webhook_port="8443"),
    dict(phase="serving", port="45877", ports="45877 45878", zone_cidr="169.254.77.0/30",
         netmap="10.8.1.0/24=169.254.96.0/24 мусор 10.8.3.0/24=169.254.97.0/24", webhook_port="443"),
    dict(phase="taking", port="45877", ports="45877 мусор 70000 0", webhook_port="443"),
    dict(phase="relay", port="45877", ports="45877 45878", relay_to="203.0.113.5:45877",
         netmap="10.8.1.0/24=169.254.96.0/24"),
    dict(phase="relay", relay_to="203.0.113.5", port="45877"),
    dict(phase="relay", relay_to="", port="45877"),
    dict(phase="idle", port="45877"),
    dict(phase="dancing", port="45877"),
    dict(phase="serving", port="не число", zone_cidr="мусор", webhook_port="тоже"),
    dict(phase="idle", tg="up", zone_tg_cidr="169.254.77.12/30"),
    dict(phase="serving", port="45877", tg="up", zone_tg_cidr="мусор"),
    dict(),
], ids=["serving", "serving-two-clones", "taking", "relay", "relay-no-port", "relay-no-target", "idle", "unknown",
        "garbage", "telegram-exit", "telegram-exit-garbage", "absent"])
@pytest.mark.parametrize("enabled", [True, False], ids=["filter", "nat-only"])
def test_the_guest_zone(host_mode, zone_state, monkeypatch, tmp_path, state, enabled):
    (tmp_path / "reserve").mkdir(exist_ok=True)
    (tmp_path / "reserve" / "tg_pool.json").write_text('{"pool": ["149.154.160.0/19", "198.51.100.7"]}')
    monkeypatch.setattr(nftguard, "wan_ifaces", lambda: ["eth0"])
    _conf(monkeypatch, **{"app.firewall.enabled": enabled})
    if state:
        zone_state(**state)
    got = same(ADMIN).host
    if state.get("phase") == "serving" and state.get("port") == "45877":
        assert got.guest_phase == "serving" and got.tg_pool4, "сценарий собран не так"
    if state.get("zone_tg_cidr") == "169.254.77.12/30":
        assert got.zone_tg_if and got.tg_out4, "сценарий собран не так"


def test_a_relay_target_with_an_empty_port_is_refused_by_both(host_mode, zone_state, monkeypatch):
    zone_state(phase="relay", port="45877", relay_to="203.0.113.5:")
    _conf(monkeypatch)
    with pytest.raises(nftguard.GuardError):
        nftguard.to_host(nftguard.build_spec(ADMIN))
    with pytest.raises(spec.SpecError) as ei:
        _new(ADMIN)
    assert ei.value.field == "relay_to"


@pytest.mark.parametrize("phase", ["taking", "serving", "relay", "idle"])
@pytest.mark.parametrize("rf_cidr", ["169.254.77.8/30", None, "не сеть", "169.254.77.4/32"])
def test_the_rf_veth_of_the_guest(host_mode, rf_zone_state, monkeypatch, phase, rf_cidr):
    monkeypatch.setattr(nftguard, "link_ifaces", lambda: ["awglink", "awglink2"])
    state = dict(phase=phase, port="45877", relay_to="203.0.113.5:45877")
    if rf_cidr is not None:
        state["zone_rf_cidr"] = rf_cidr
    rf_zone_state(**state)
    _conf(monkeypatch)
    got = same(ADMIN).host
    if phase in ("taking", "serving") and rf_cidr in ("169.254.77.8/30", None):
        assert got.guest_rf_if and got.guest_rf_zone4, "сценарий собран не так"


# ── test_nftguard_pair: сервер с парой ───────────────────────────────────────

@pytest.mark.parametrize("conf", [pair_group.PAIR_STAGED, pair_group.PAIR_LINKED, None, "",
                                  "[Peer]\nAllowedIPs = мусор\n", "[Peer]\nAllowedIPs = 999.1.1.1/32\n"],
                         ids=["staged", "linked", "absent", "empty", "garbage", "bad-address"])
@pytest.mark.parametrize("kw", [{}, {"reserve.pair_channel_port": 9900}, {"app.firewall.enabled": False}],
                         ids=["default", "port", "nat-only"])
def test_the_pair_link(pair_dir, monkeypatch, conf, kw):
    got = _same_as(pair_group._spec(pair_dir, monkeypatch, conf=conf, **kw), admin=["10.9.1.2"]).host
    if conf in (pair_group.PAIR_STAGED, pair_group.PAIR_LINKED):
        assert got.pair_if == "awgpair" and got.pair_peer4, "сценарий собран не так"


# ── test_nftguard_quorum: ответчик кворума ───────────────────────────────────

@pytest.mark.parametrize("conf", [quorum_group.WITH_A, quorum_group.WITH_B, quorum_group.CLIENTS, None, "мусор"],
                         ids=["line-a", "line-b", "no-second-address", "absent", "garbage"])
@pytest.mark.parametrize("kw", [{}, {"reserve.quorum": {"port": 9911}}, {"app.firewall.enabled": False}],
                         ids=["default", "port", "nat-only"])
def test_the_quorum_responder(quorum_dir, monkeypatch, conf, kw):
    got = _same_as(quorum_group._spec(quorum_dir, monkeypatch, conf, **kw), admin=["10.9.1.2"]).host
    if conf in (quorum_group.WITH_A, quorum_group.WITH_B):
        assert got.probe_resp4 and got.probe_port, "сценарий собран не так"


def test_the_quorum_port_falls_back_alike(quorum_dir, monkeypatch):
    from awgbot.infra import quoprobe
    from awgbot.util.quorum import timing

    def _boom():
        raise RuntimeError("настройки недоступны")

    monkeypatch.setattr(quoprobe, "port", _boom)
    monkeypatch.setattr(timing, "DEFAULT_PORT", 8790)
    _same_as(quorum_group._spec(quorum_dir, monkeypatch, quorum_group.WITH_A), admin=["10.9.1.2"])


# ── test_nftguard_rfpeer: шлюзы второго сервера ──────────────────────────────

@pytest.mark.parametrize("offer, slot", [(None, False), (False, False), (True, False), (False, True), (True, True)])
@pytest.mark.parametrize("filtering", [True, False], ids=["filter", "nat-only"])
def test_gateways_of_the_second_server(rfpeer_host, monkeypatch, offer, slot, filtering):
    from awgbot.infra.routing import rfpeer as rfp
    rfpeer_group._conf(monkeypatch, filtering)
    if offer is None:
        rfp.remove()
    else:
        rfp.write(offer, slot, "2026-11-02T14:05:00")
    got = same(["10.9.1.2"]).host
    assert bool(got.rfp_offer4) is bool(offer) and bool(got.rfp_self4) is bool(slot), "сценарий собран не так"


def test_gateways_of_the_second_server_without_the_pair_or_the_links(rfpeer_host, monkeypatch):
    from awgbot.infra.routing import rfpeer as rfp
    rfpeer_group._conf(monkeypatch)
    rfp.write(True, True)
    (rfpeer_host / "awglink.conf").unlink()
    same(["10.9.1.2"])
    (rfpeer_host / "awgpair.conf").unlink()
    same(["10.9.1.2"])
    rfp.rfpeer_path().write_text("{не json", encoding="utf-8")
    same(["10.9.1.2"])


# ── test_nftguard_core: перевод в договор службы хоста ───────────────────────
# Там `to_host` проверяется на спецификациях, собранных руками; здесь те же
# значения приходят фактами, и новый путь даёт то же, что `to_host` от
# спецификации прежнего сборщика с этими значениями.

class _Src:
    def __init__(self, facts: Facts, admin=(), transit=(), extra=(), held=None) -> None:
        self._facts, self._admin, self._transit, self._extra, self._held = facts, admin, transit, extra, held or {}

    def facts(self) -> Facts:
        return self._facts

    def admin_addrs(self):
        return list(self._admin)

    def transit_links(self):
        return list(self._transit)

    def channel_extra(self):
        return list(self._extra)

    def held_hosts(self):
        return self._held


def _facts(**kw) -> Facts:
    base = dict(ssh_port=2222, allow=(), enabled=True, open_tcp=(), open_udp=(), tunnel_nets4=(), tunnel_ifs=(),
                awg_ports=(), zone_link_ports=(), link_ifs=(), link_peers4=(), channel_port=0, wan_ifs=())
    base.update(kw)
    return Facts(**base)


def _old(**kw) -> nftguard.GuardSpec:
    return nftguard.GuardSpec(ssh_port=2222, **kw)


def test_lists_and_ports_go_over_alike():
    src = _Src(_facts(allow=("203.0.113.7", "2001:db8::/32"), tunnel_nets4=("10.8.1.0/24",), tunnel_ifs=("awg0",),
                      awg_ports=(51820,), zone_link_ports=(51840,), open_tcp=(443,), open_udp=(5353,),
                      link_ifs=("awglink", "awglink2"), link_peers4=("10.99.99.2",), channel_port=8787,
                      wan_ifs=("eth0",)),
               admin=["10.8.1.2"], transit=["awglink", "awglink2"], extra=[8788])
    want = _old(ssh_allow4=["203.0.113.7/32"], ssh_allow6=["2001:db8::/32"], tunnel_nets4=["10.8.1.0/24"],
                tunnel_admin4=["10.8.1.2"], tunnel_ifs=["awg0"], udp_ports=[51820, 51840], open_tcp=[443],
                open_udp=[5353], nat_exclude_ifs=["awg0", "awglink", "awglink2"],
                peer_link_ifs=["awglink", "awglink2"], peer_link_block=["awglink", "awglink2"],
                link_peers4=["10.99.99.2"], link_ifs=["awglink", "awglink2"], link_channel_port=8787,
                link_channel_extra=[8788], wan_ifs=["eth0"])
    assert spec.build(src).host == nftguard.to_host(want)


def test_empty_values_become_none_alike():
    src = _Src(_facts(enabled=False))
    assert spec.build(src).host == nftguard.to_host(_old(ssh_open=True, filter=False))


def test_single_values_go_over_alike():
    from awgbot.agent.firewall.spec.sources import Pair, Probe, ZoneTg
    zone = Zone(phase="serving", udp_port=51830, veth_if="awggv-h", zone4="169.254.77.2", zone_net4="169.254.77.0/30",
                webhook_port=8443, tg_pool4=("149.154.160.0/20",), rf_if="awggr-h", rf_zone4="169.254.77.6",
                udp_ports=(51830, 51831), pool4=("169.254.96.0/24",))
    src = _Src(_facts(admin_dns4="10.255.53.53", lan_space4="10.240.0.0/12", pair=Pair("awgpair", "169.254.99.2", 8790),
                      zone=zone, probe=Probe("awg0", "169.254.88.0/26", "169.254.88.1", 8789),
                      zone_tg=ZoneTg("awggx-h", "169.254.77.8/30", ("91.108.4.0/22",)),
                      rfp_offer4="169.254.99.2", rfp_self4="169.254.99.1"))
    want = _old(ssh_open=True, admin_dns4="10.255.53.53", lan_space4="10.240.0.0/12", pair_if="awgpair",
                pair_peer4="169.254.99.2", pair_port=8790, guest_phase="serving", guest_udp_port=51830,
                guest_udp_ports=[51830, 51831], guest_veth_if="awggv-h", guest_zone4="169.254.77.2",
                guest_zone_net4="169.254.77.0/30", guest_pool4=["169.254.96.0/24"], guest_webhook_port=8443,
                tg_pool4=["149.154.160.0/20"], guest_rf_if="awggr-h", guest_rf_zone4="169.254.77.6",
                probe_if="awg0", probe_net4="169.254.88.0/26", probe_resp4="169.254.88.1", probe_port=8789,
                zone_tg_if="awggx-h", zone_tg_net4="169.254.77.8/30", tg_out4=["91.108.4.0/22"],
                rfp_offer4="169.254.99.2", rfp_self4="169.254.99.1")
    assert spec.build(src).host == nftguard.to_host(want)


def test_names_quarantine_and_relay_go_over_alike():
    answers = {"b.example.org": ["198.51.100.3"], "a.example.org": ["203.0.113.9"]}
    src = _Src(_facts(allow=("b.example.org", "a.example.org"), link_ifs=("awglink3",), quarantine_ifs=("awglink3",),
                      quarantine=(Quarantined("awglink3", "10.99.97.1", "10.99.97.2"),),
                      zone=Zone(phase="relay", relay_to="198.51.100.77:51830", relay_udp_port=51830,
                                relay_udp_ports=(51830,))))
    want = _old(ssh_allow4=["198.51.100.3/32", "203.0.113.9/32"],
                ssh_hosts={"b.example.org": ["198.51.100.3/32"], "a.example.org": ["203.0.113.9/32"]},
                link_ifs=["awglink3"], nat_exclude_ifs=["awglink3"], quarantine_ifs=["awglink3"],
                quarantine_pairs=[("awglink3", "10.99.97.1", "10.99.97.2")], guest_phase="relay",
                relay_to="198.51.100.77:51830", relay_udp_port=51830, relay_udp_ports=[51830])
    assert spec.build(src, resolve=lambda h: answers.get(h, [])).host == nftguard.to_host(want)


@pytest.mark.parametrize("relay", ["198.51.100.77", "198.51.100.77:", ":51830", "198.51.100.77:5x"])
def test_a_relay_that_is_not_address_and_port_is_refused_alike(relay):
    with pytest.raises(nftguard.GuardError):
        nftguard.to_host(_old(guest_phase="relay", relay_to=relay))
    with pytest.raises(spec.SpecError) as ei:
        spec.build(_Src(_facts(zone=Zone(phase="relay", relay_to=relay))))
    assert (ei.value.field, ei.value.value) == ("relay_to", relay)


def test_an_unknown_phase_draws_no_zone_alike():
    zone = Zone(phase="bogus", veth_if="awggv-h", zone4="169.254.77.2", zone_net4="169.254.77.0/30")
    want = _old(ssh_open=True, guest_phase="bogus", guest_veth_if="awggv-h", guest_zone4="169.254.77.2",
                guest_zone_net4="169.254.77.0/30")
    got = spec.build(_Src(_facts(zone=zone))).host
    assert got == nftguard.to_host(want) and got.guest_phase == ""
