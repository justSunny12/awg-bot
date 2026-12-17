"""Сторона шлюза модуля `fw`: таблица защиты `inet awg_gw_guard` и таблица локальной сети
`inet awg_lan` со слов ядра, чужая цепочка `ip filter FORWARD`, наборы с динамикой
(`gw_set_put`) и локальные настройки файервола шлюза (`gw_local`, `gw_local_put`).

Таблицу защиты рендерит скрипт обвязки; здесь она стоит в подставном ядре в форме договора
(шапка раздела шлюза `fw/model.py`): переход на `ssh_in` для обоих семейств, `lan6` и
`tunnel_ssh4` в `tunnel_in`; набора IPv6 списка входа нет — по IPv6 к SSH не пускается никто.

Цена ошибки: разбор таблицы ошибся — проверки монитора шлюза зеленеют на сломанной обвязке
или перезапускают её без нужды; адрес IPv4 в наборе IPv6 (или наоборот) — nft отвергает
транзакцию, и SSH снаружи пускает прошлый список; туннельный адрес вне туннеля в
`tunnel_ssh4` — запись, открывающая sshd тому, кого никто не вносил; тот же состав,
переставленный в ядро, — запись на каждом такте; значение не по форме в `firewall.env` —
исполнение строки от root (файл читает sh); чужие строки файла, потерянные при записи, —
ручные настройки шлюза пропадают.
"""
from __future__ import annotations

import ipaddress

import pytest

from awgbot.core.fw.model import Forward, ForwardAccept, GwLocal, GwPort
from awgbot.core.fw.gw import tables

from tests5.core.fw._make import FW_ENV, GW_GUARD
from tests5.core.fw._nft import Nft
from tests5.kit.core import outcome

GW_TABLE = """table inet awg_gw_guard {
    set tunnel_nets4 { type ipv4_addr; flags interval; elements = { 10.9.1.0/24, 10.99.99.0/30 } }
    set admin4 { type ipv4_addr; flags interval; elements = { 10.9.1.2 } }
    set tunnel_ssh4 { type ipv4_addr; flags interval; }
    set lan4 { type ipv4_addr; flags interval; elements = { 192.168.68.0/24 } }
    set lan6 { type ipv6_addr; flags interval; elements = { fe80::/10, fc00::/7 } }
    set peer_nets4 { type ipv4_addr; flags interval; }
    set server4 { type ipv4_addr; flags interval; }
    set ssh_allow4 { type ipv4_addr; flags interval; elements = { 203.0.113.7 } }
    chain input {
        type filter hook input priority 0; policy accept;
        ip saddr @tunnel_nets4 jump tunnel_in
        tcp dport 2222 jump ssh_in
    }
    chain tunnel_in {
        ip saddr @admin4 accept
        ip saddr 10.99.99.1 tcp dport 2222 accept
        ip saddr @tunnel_ssh4 tcp dport 2222 accept
        drop
    }
    chain ssh_in {
        ip saddr @lan4 accept
        ip6 saddr @lan6 accept
        ip saddr @peer_nets4 accept
        ip saddr @server4 accept
        ip saddr @ssh_allow4 accept
        drop
    }
    chain postrouting {
        type nat hook postrouting priority 100; policy accept;
        ip saddr @tunnel_nets4 oifname "end0" masquerade
        oifname "awg0" masquerade
        iifname "awglink" ip saddr @peer_nets4 ip daddr 192.168.68.1 masquerade
    }
}
"""
OLD_GW_TABLE = """table inet awg_gw_guard {
    set tunnel_nets4 { type ipv4_addr; flags interval; elements = { 10.9.1.0/24 } }
    set ssh_allow4 { type ipv4_addr; flags interval; }
    set server4 { type ipv4_addr; flags interval; }
    set lan4 { type ipv4_addr; flags interval; }
}
"""


@pytest.fixture()
def nft(core_system):
    return Nft(core_system)


@pytest.fixture()
def gw(nft):
    nft.load(GW_TABLE)
    return nft


def _elems(nft, name):
    return sorted(str(ipaddress.ip_network(e, strict=False)) for e in nft.set_elems(GW_GUARD, name))


# ── gw_table ─────────────────────────────────────────────────────────────────
def test_the_guard_table_is_read_into_sets_chains_masquerade_and_ssh_ports(core_gateway, core_system, core_as, gw):
    for cls in ("agent", "cli"):
        t = core_as(cls).call("fw.gw_table")
        assert t.present is True
        sets = {s.name: tuple(sorted(s.elems)) for s in t.sets}
        assert sets["tunnel_nets4"] == ("10.9.1.0/24", "10.99.99.0/30"), sets
        assert sets["lan6"] == ("fc00::/7", "fe80::/10"), sets
        assert sets["admin4"] == ("10.9.1.2",) and "ssh_allow6" not in sets, sets
        assert set(t.chains) == {"input", "tunnel_in", "ssh_in", "postrouting"}, t.chains
        assert sorted(t.masq_ifaces) == ["awg0", "end0"], t.masq_ifaces
        assert t.router_masq == ("192.168.68.1",), t.router_masq
        assert GwPort("input", 2222) in t.ssh_ports and GwPort("tunnel_in", 2222) in t.ssh_ports, t.ssh_ports


def test_an_absent_guard_table_is_a_fact_not_a_failure(core_gateway, core_system, core_as, nft):
    t = core_as("agent").call("fw.gw_table")
    assert (t.present, t.sets, t.chains, t.masq_ifaces, t.router_masq, t.ssh_ports) == (False, (), (), (), (), ())


@pytest.mark.parametrize("answer", [dict(out="Error: not json\n"), dict(code=2, err="Error: Operation not permitted\n")],
                         ids=["not-json", "code-2"])
def test_an_unreadable_guard_table_is_failed_not_absent(core_gateway, core_system, core_as, answer):
    core_system.program("nft", **answer)
    assert core_as("agent").refused("fw.gw_table").name == "failed"


def test_without_nft_the_guard_table_is_unavailable(core_gateway, core_system, core_as):
    outcome.assert_refusal(core_as("agent").refused("fw.gw_table"), "unavailable", "program", program="nft")


# ── gw_lan_table ─────────────────────────────────────────────────────────────
LAN = """table inet awg_lan {
    set lan_vpn4 { type ipv4_addr; flags interval; elements = { 1.1.1.0/24, 8.8.8.8 } }
    set lan_vpn_nets4 { type ipv4_addr; flags interval; }
    chain prerouting {
        type filter hook prerouting priority -150; policy accept;
        iifname "end0" accept
        iifname "end0" counter packets 777 bytes 77700 accept
        counter packets 5 bytes 500
    }
    chain input {
        type filter hook input priority 0; policy accept;
        udp dport 53 counter packets 42 bytes 4200 accept
    }
}
"""


def test_the_lan_table_is_read_tersely_with_the_first_counter_of_each_chain(core_gateway, core_system, core_as, nft):
    nft.load(LAN)
    t = core_as("agent").call("fw.gw_lan_table")
    assert t.present is True
    assert set(t.chains) == {"prerouting", "input"}
    assert {c.name for c in t.sets} == {"lan_vpn4", "lan_vpn_nets4"}, t.sets
    assert (t.lan_pkts, t.dns_pkts) == (777, 42), (t.lan_pkts, t.dns_pkts)


def test_an_absent_lan_table_is_not_present(core_gateway, core_system, core_as, nft):
    t = core_as("agent").call("fw.gw_lan_table")
    assert (t.present, t.sets, t.chains, t.lan_pkts, t.dns_pkts) == (False, (), (), 0, 0)


def test_a_lan_table_without_counters_counts_zero(core_gateway, core_system, core_as, nft):
    nft.load("table inet awg_lan {\n chain prerouting {\n type filter hook prerouting priority -150; policy accept;\n"
             " }\n}\n")
    t = core_as("agent").call("fw.gw_lan_table")
    assert t.present is True and (t.lan_pkts, t.dns_pkts) == (0, 0) and t.chains == ("prerouting",), t


# ── gw_forward ───────────────────────────────────────────────────────────────
IPT_OURS = ("-P FORWARD DROP\n"
            "-A FORWARD -o awglink -j ACCEPT\n"
            "-A FORWARD -i awglink -m comment --comment awg-bot -j ACCEPT\n"
            '-A FORWARD -i awg0 -m comment --comment "awg-bot" -j ACCEPT\n'
            "-A FORWARD -j ufw-user-forward\n"
            "-A FORWARD -i br0 ! -o br0 -j ACCEPT\n"
            "-A FORWARD -i eth0 -m comment --comment docker -j ACCEPT\n"
            "-A FORWARD -o eth0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT\n")


def _forward_chain(nft, policy):
    nft.load(f"table ip filter {{\n chain FORWARD {{\n type filter hook forward priority 0; policy {policy};\n }}\n}}\n")


def test_forward_reads_the_foreign_policy_and_only_our_accepts(core_gateway, core_system, core_as, nft):
    _forward_chain(nft, "drop")
    core_system.program("iptables", out=IPT_OURS)
    for cls in ("agent", "cli"):
        f = core_as(cls).call("fw.gw_forward")
        assert f.policy == "DROP", f
        assert sorted(f.accepts, key=lambda a: (a.dir, a.iface)) == [
            ForwardAccept("in", "awg0"), ForwardAccept("in", "awglink"), ForwardAccept("out", "awglink")], f


def test_no_foreign_forward_chain_is_no_policy(core_gateway, core_system, core_as, nft):
    core_system.program("iptables", out="-P FORWARD ACCEPT\n")
    assert core_as("agent").call("fw.gw_forward") == Forward(None, ())


def test_an_accepting_foreign_chain_reads_as_accept(core_gateway, core_system, core_as, nft):
    _forward_chain(nft, "accept")
    core_system.program("iptables", out="-P FORWARD ACCEPT\n")
    assert core_as("agent").call("fw.gw_forward").policy == "ACCEPT"


def test_a_held_xtables_lock_is_busy_not_an_empty_chain(core_gateway, core_system, core_as, nft):
    """Замок xtables занят — цепочка не прочиталась: это «занято», а не «наших разрешений нет»
    (иначе при чужом DROP — ложная тревога «транзит перекрыт»)."""
    _forward_chain(nft, "drop")
    core_system.program("iptables", code=4, err="Another app is currently holding the xtables lock. "
                                                "Stopped waiting after 2s.\n")
    outcome.assert_refusal(core_as("agent").refused("fw.gw_forward"), "busy", "xtables")


def test_a_stuck_iptables_is_a_refusal_not_no_accepts(core_gateway, core_system, core_as, core_scaled, nft):
    core_scaled(tables.READ_S)
    _forward_chain(nft, "drop")
    core_system.program("iptables", hang=True)
    err = core_as("agent").refused("fw.gw_forward")
    assert err.name == "failed" and err.data.get("why") == "timeout", err


@pytest.mark.parametrize("text, want", [("1\n", True), ("0\n", False), (None, None), ("x\n", None)],
                         ids=["on", "off", "no-file", "garbage"])
def test_the_kernel_forwarding_switch_is_read_with_the_chain(core_gateway, core_system, core_as, nft, text, want):
    """Пересылка IPv4 выключена — транзита пользователей нет при любой цепочке; файл не прочитан — «не узнать»,
    а не «выключена» (иначе ложная красная проверка на шлюзе)."""
    _forward_chain(nft, "accept")
    core_system.program("iptables", out="-P FORWARD ACCEPT\n")
    if text is not None:
        core_system.file("/proc/sys/net/ipv4/ip_forward", text)
    got = core_as("agent").call("fw.gw_forward")
    assert got.ip_forward is want and got.policy == "ACCEPT", got


# ── gw_set_put ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name, elems", [
    ("ssh_allow4", ("203.0.113.7", "198.51.100.0/24")),
    ("lan6", ("fe80::/10", "fc00::/7", "2001:db8:68::/64")),
    ("lan4", ("192.168.68.0/24", "192.168.1.0/24")),     # в таблице уже 192.168.68.0/24: состав — другой
    ("server4", ("198.51.100.20",)),
    ("tunnel_ssh4", ("10.9.1.7", "10.9.1.16/28")),
])
def test_a_set_takes_its_whole_composition_in_one_transaction(core_gateway, core_system, core_as, gw, name, elems):
    before = gw.changes()
    assert core_as("agent").call("fw.gw_set_put", name=name, elems=elems) is True
    assert gw.changes() == before + 1, "состав ушёл в ядро не одной транзакцией"
    assert _elems(gw, name) == sorted(str(ipaddress.ip_network(e, strict=False)) for e in elems)


def test_the_service_adds_nothing_to_a_composition(core_gateway, core_system, core_as, gw):
    """Состав `lan6` целиком даёт вызывающий: локальные диапазоны служба хоста сама не дописывает."""
    assert core_as("agent").call("fw.gw_set_put", name="lan6", elems=("2001:db8:68::/64",)) is True
    assert _elems(gw, "lan6") == ["2001:db8:68::/64"]


def test_the_same_composition_in_another_spelling_touches_nothing(core_gateway, core_system, core_as, gw):
    agent = core_as("agent")
    agent.call("fw.gw_set_put", name="ssh_allow4", elems=("203.0.113.7", "198.51.100.0/24"))
    before = gw.changes()
    assert agent.call("fw.gw_set_put", name="ssh_allow4", elems=("198.51.100.9/24", "203.0.113.7/32")) is False
    assert gw.changes() == before


def test_an_empty_composition_empties_the_set(core_gateway, core_system, core_as, gw):
    assert core_as("agent").call("fw.gw_set_put", name="ssh_allow4", elems=()) is True
    assert gw.set_elems(GW_GUARD, "ssh_allow4") == []


@pytest.mark.parametrize("name, bad", [
    ("ssh_allow4", "2001:db8::1"), ("lan6", "192.168.68.0/24"),
    ("lan4", "fe80::/10"), ("server4", "2001:db8::2"), ("ssh_allow4", "home.example.org"),
    ("ssh_allow4", "203.0.113.7; flush ruleset"),
    ("tunnel_ssh4", "10.9.2.7"), ("tunnel_ssh4", "10.9.0.0/16"), ("tunnel_ssh4", "2001:db8::1"),
])
def test_an_element_of_another_family_or_outside_the_tunnel_is_invalid(core_gateway, core_system, core_as, gw, name, bad):
    before = gw.changes()
    err = core_as("agent").refused("fw.gw_set_put", name=name, elems=(bad,))
    assert err.name == "invalid", err
    assert gw.changes() == before


@pytest.mark.parametrize("name", ["lan6", "tunnel_ssh4"])
def test_a_set_of_the_old_binding_is_invalid_absent(core_gateway, core_system, core_as, nft, name):
    """Обвязка прежнего вида (без новых наборов) — `invalid{why: absent}`: правило встаёт
    перевыставлением обвязки, а не правкой набора."""
    nft.load(OLD_GW_TABLE)
    outcome.assert_refusal(core_as("agent").refused("fw.gw_set_put", name=name, elems=()), "invalid", "absent")


def test_without_the_table_a_set_is_invalid_absent(core_gateway, core_system, core_as, nft):
    outcome.assert_refusal(core_as("agent").refused("fw.gw_set_put", name="ssh_allow4", elems=("203.0.113.7",)),
                           "invalid", "absent")


def test_the_generator_s_sets_are_not_dynamic(core_gateway, core_system, core_as, gw):
    with pytest.raises(Exception) as e:
        core_as("agent").raw("fw.gw_set_put", {"name": "tunnel_nets4", "elems": []})
    assert getattr(e.value, "name", None) == "invalid", e.value
    assert _elems(gw, "tunnel_nets4") == ["10.9.1.0/24", "10.99.99.0/30"]


def test_a_kernel_refusal_of_a_set_is_failed(core_gateway, core_system, core_as, gw):
    gw.fail("load")
    assert core_as("agent").refused("fw.gw_set_put", name="ssh_allow4", elems=("198.51.100.1",)).name == "failed"


# ── gw_local / gw_local_put ──────────────────────────────────────────────────
FULL = ('# руками\nADMIN_IPS_EXTRA="10.9.1.7 10.9.1.8"\nSSH_PORT="2222"\nSSH_FILTER="1"\n'
        'SSH_ALLOW="home.example.org 203.0.113.7 2001:db8::/32"\nSSH_ALLOW_RESOLVED="198.51.100.4 2001:db8::4"\n'
        'FOO="bar"\n')


def test_without_the_file_nothing_is_set(core_gateway, core_system, core_as):
    for cls in ("agent", "cli"):
        assert core_as(cls).call("fw.gw_local") == GwLocal()


def test_the_file_reads_into_its_fields(core_gateway, core_system, core_as):
    core_system.file(FW_ENV, FULL)
    got = core_as("agent").call("fw.gw_local")
    assert got == GwLocal(admin_ips_extra=("10.9.1.7", "10.9.1.8"), ssh_port=2222, ssh_filter=True,
                          ssh_allow=("home.example.org", "203.0.113.7", "2001:db8::/32"),
                          ssh_allow_resolved=("198.51.100.4", "2001:db8::4")), got


def test_a_key_missing_from_the_file_reads_as_not_set(core_gateway, core_system, core_as):
    core_system.file(FW_ENV, 'SSH_FILTER="0"\n')
    assert core_as("agent").call("fw.gw_local") == GwLocal(ssh_filter=False)


@pytest.mark.parametrize("line", ['SSH_PORT="abc"\n', 'SSH_PORT="70000"\n', 'ADMIN_IPS_EXTRA="fe80::1%$(id)"\n'])
def test_a_line_out_of_its_key_s_shape_is_failed_read(core_gateway, core_system, core_as, line):
    core_system.file(FW_ENV, line)
    outcome.assert_refusal(core_as("agent").refused("fw.gw_local"), "failed", "read")


def test_an_unreadable_file_is_failed_read(core_gateway, core_system, core_as):
    core_system.unreadable(FW_ENV)
    outcome.assert_refusal(core_as("agent").refused("fw.gw_local"), "failed", "read")


def test_a_put_writes_the_named_fields_and_keeps_the_rest(core_gateway, core_system, core_as):
    core_system.file(FW_ENV, FULL)
    agent = core_as("agent")
    assert agent.call("fw.gw_local_put", patch=GwLocal(ssh_port=2200, ssh_filter=False)) is True
    got = agent.call("fw.gw_local")
    assert (got.ssh_port, got.ssh_filter) == (2200, False)
    assert got.ssh_allow == ("home.example.org", "203.0.113.7", "2001:db8::/32"), "неназванное поле потеряно"
    assert got.admin_ips_extra == ("10.9.1.7", "10.9.1.8")
    text = core_system.read(FW_ENV).decode()
    assert 'FOO="bar"' in text, "чужая строка файла потеряна"
    assert core_system.mode(FW_ENV) == 0o644, "файл читают юнит и скрипт"


def test_a_put_into_no_file_creates_it(core_gateway, core_system, core_as):
    core_system.dir("/etc/awg-gw")
    agent = core_as("agent")
    assert agent.call("fw.gw_local_put", patch=GwLocal(ssh_allow=("203.0.113.7", "2001:db8::/32"))) is True
    assert agent.call("fw.gw_local").ssh_allow == ("203.0.113.7", "2001:db8::/32")


def test_a_put_over_an_unreadable_file_is_failed_read_and_the_file_untouched(core_gateway, core_system, core_as):
    """Отказ чтения — не «файла нет»: запись только названных полей стёрла бы прочие ключи."""
    core_system.file(FW_ENV, FULL)
    real = core_system.unreadable(FW_ENV)
    before = real.stat()
    err = core_as("agent").refused("fw.gw_local_put", patch=GwLocal(ssh_port=2200))
    outcome.assert_refusal(err, "failed", "read")
    after = real.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns), "файл переписан"


def test_a_put_over_a_file_beyond_the_limit_is_failed_read_and_the_file_untouched(core_gateway, core_system, core_as):
    big = FULL + "#" * (64 << 10) + "\n"
    core_system.file(FW_ENV, big)
    err = core_as("agent").refused("fw.gw_local_put", patch=GwLocal(ssh_port=2200))
    outcome.assert_refusal(err, "failed", "read")
    assert core_system.read(FW_ENV).decode() == big, "файл длиннее предела переписан"


def test_the_same_content_does_not_touch_the_file(core_gateway, core_system, core_as):
    core_system.file(FW_ENV, FULL)
    agent = core_as("agent")
    agent.call("fw.gw_local_put", patch=GwLocal(ssh_port=2200))
    before = core_system.path(FW_ENV).stat()
    assert agent.call("fw.gw_local_put", patch=GwLocal(ssh_port=2200)) is False
    after = core_system.path(FW_ENV).stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns), "тот же текст переписан"


@pytest.mark.parametrize("patch", [
    GwLocal(ssh_allow=("a; rm -rf /",)), GwLocal(ssh_allow=("a.b`id`",)), GwLocal(ssh_allow=('203.0.113.7"',)),
    GwLocal(admin_ips_extra=("fe80::1%$(id)",)), GwLocal(admin_ips_extra=("not-an-ip",)),
    GwLocal(ssh_allow_resolved=("home.example.org",)),
], ids=["semicolon", "backtick", "quote", "zone-subst", "not-ip", "name-resolved"])
def test_a_value_out_of_the_field_s_shape_is_invalid_and_the_file_untouched(core_gateway, core_system, core_as, patch):
    core_system.file(FW_ENV, FULL)
    before = core_system.read(FW_ENV)
    assert core_as("agent").refused("fw.gw_local_put", patch=patch).name == "invalid"
    assert core_system.read(FW_ENV) == before


def test_a_file_that_cannot_be_written_is_failed_write(core_gateway, core_system, core_as):
    core_system.file("/etc/awg-gw", "не каталог\n")
    outcome.assert_refusal(core_as("agent").refused("fw.gw_local_put", patch=GwLocal(ssh_port=2200)), "failed",
                           "read")


def test_the_gateway_sets_sit_where_the_contract_puts_them(gw):
    """Самопроверка картины: таблица шлюза теста — та, что описывает договор (IPv6 в `ssh_in`,
    туннельные адреса списка в `tunnel_in` раньше `drop`)."""
    from tests5.core.fw._verdict import Packet, walk
    t = gw.table(GW_GUARD)
    assert walk(t, "input", Packet("2001:db8::99", 2222)).verdict == "drop"
    assert walk(t, "input", Packet("fe80::5", 2222, "end0")).verdict == "accept"
    assert walk(t, "input", Packet("10.9.1.50", 2222, "awg0")).verdict == "drop"
    gw.edit_set(GW_GUARD, "tunnel_ssh4", ["10.9.1.50"])
    assert walk(gw.table(GW_GUARD), "input", Packet("10.9.1.50", 2222, "awg0")).verdict == "accept"


def test_a_kernel_refusal_of_a_set_names_the_step_the_program_and_its_errors(core_gateway, core_system, core_as, gw):
    gw.fail("load", err="Error: Could not process rule: No buffer space available\n")
    err = core_as("agent").refused("fw.gw_set_put", name="ssh_allow4", elems=("198.51.100.1",))
    outcome.assert_refusal(err, "failed", "load", program="nft", code=1)
    assert "No buffer space" in err.data["detail"], err.data
