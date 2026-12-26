"""Допуск: каждая причина находится одна, причины идут по порядку, непрочитанное — отказ, данные 4.2.0 не тронуты.

Цена ошибки: пропущенная причина — перенос посреди хода, который довести будет некому; лишняя — сервер, который не
перенести вовсе, с советом, который не помогает.
"""
from __future__ import annotations

import json
import sqlite3

import pytest

from awgbot.agent.slots.model import GATEWAYS_MAX
from awgbot.agent.traffic.model import RESET_DAY
from awgbot.core.route import model as route
from awgbot.upgrade42 import admission
from awgbot.upgrade42.__main__ import REFUSED, main
from awgbot.upgrade42.admission import common, server
from awgbot.upgrade42.rules.files import OWN, OWN_KEPT
from awgbot.upgrade42.source import dnsmasq, host, interfaces
from awgbot.upgrade42.source.env import ENV
from awgbot.upgrade42.source.transactions import DATA, GW
from tests5.upgrade42.conftest import SETS
from tests5.upgrade42.host import AWG, BUILT, DNSMASQ, FACTS, KEY, LAN, RESOLVER, Host

QUIET = [n for n in SETS if not n.startswith("pair_")]
MB = 1024 * 1024


def verdict(h: Host, built: str = "") -> admission.Verdict:
    return admission.inspect(h.root, FACTS, built)[0]


def codes(h: Host, built: str = "") -> list[str]:
    return [r.code for r in verdict(h, built).refusals]


def only(h: Host) -> tuple[str, tuple[str, ...]]:
    """Единственная причина; их больше — признаки задели друг друга."""
    found = verdict(h).refusals
    assert len(found) == 1, found
    return found[0].code, found[0].what


def j(**body: object) -> str:
    return json.dumps(body)


def bytes_of(h: Host) -> dict[str, bytes]:
    return {str(p.relative_to(h.root)): p.read_bytes() for p in h.root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("name", QUIET)
def test_a_quiet_installation_is_let_in_and_left_as_it_was(at_host, name):
    h = at_host(name)
    was = bytes_of(h)
    got, site = admission.inspect(h.root, FACTS)
    assert got == ((), ()) and site is not None and (site.role, site.awg_dir) == (h.role, AWG)
    assert bytes_of(h) == was


@pytest.mark.parametrize("name", ["pair_one_admin", "pair_two_admins"])
def test_a_pair_is_refused_and_people_on_the_way_come_first(at_host, name):
    h = at_host(name)
    assert only(h) == ("pair", ("reserve_peer",))
    h.key("rsv_out", j(state="away"))
    assert codes(h) == ["moving", "pair"]


def key(name: str, value: str):
    return lambda h: h.key(name, value)


def put(path: str, text: str = "x"):
    return lambda h: h.put(path, text)


def setting(was: str, now: str):
    return lambda h: h.setting(was, now)


def unit(**now: tuple[str, str, int]):
    return lambda h: h.systemd(**now)


def restoring(h: Host) -> None:
    """Восстановление идёт: его метка и замок установки живого процесса."""
    h.put(f"{DATA}/update-running", "77\n")
    (h.root / "proc/77").mkdir(parents=True)
    h.put(f"{DATA}/.restore-prune", "")


def awg_state(text: str):
    return put(interfaces.AWG_STATE, text)


def peer(public: str, allowed: str, to: str = "awg0"):
    """Пир, дописанный в файл интерфейса руками."""
    def do(h: Host) -> None:
        at = h.root / f"{AWG[1:]}/{to}.conf"
        at.write_text(at.read_text() + f"\n[Peer]\nPublicKey = {public}\nAllowedIPs = {allowed}\n")
    return do


DEVICE = "SELECT id FROM devices WHERE private_key IS NOT NULL ORDER BY id LIMIT 1"
SERVER = {
    "fw_trial": (unit(awg_bot_fw_rollback=("active", "", 0)), "fw_trial", (host.FW_TRIAL,)),
    "fw_trial_starting": (unit(awg_bot_fw_rollback=("activating", "", 0)), "fw_trial", (host.FW_TRIAL,)),
    "update_mark": (put(f"{DATA}/update-guard"), "update", (f"{DATA}/update-guard",)),
    "update_fleet": (key("fleet_target", j(state="running")), "update", ("fleet_target",)),
    "restore_now": (restoring, "restore", ("running",)),
    "restore_left": (put(f"{DATA}/.restore-prune"), "restore", (f"{DATA}/.restore-prune",)),
    "join": (key("gw_join_2", j(id="a", state="closing")), "join", ("gw_join_2",)),
    "rekey": (key("gwlink_rekey_1", j(state="staged")), "rekey", ("gwlink_rekey_1",)),
    "rekey_odd": (key("gwlink_rekey_1", j(state="odd")), "rekey", ("gwlink_rekey_1",)),
    "rekey_cancel": (key("gwlink_rekey_cancel_2", "1"), "rekey", ("gwlink_rekey_cancel_2",)),
    "generation": (key("migration_state", "running"), "generation", ("migration_state",)),
    "phrase": (key("backup_passphrase", ""), "phrase", ("backup_passphrase",)),
    "unknown_key": (key("strange_key", "DUMMY"), "unknown", ("key:strange_key",)),
    "unknown_table": (lambda h: h.sql("CREATE TABLE odd (a)"), "unknown", ("table:odd",)),
    "unknown_secret": (put("/etc/awg-bot/conf/app2.yaml", "my_token: DUMMY\n"), "unknown", ("setting:app2.my_token",)),
    "conf_v6": (setting('server_host: "203.0.113.10"', 'server_host: "2001:db8::1"'), "conf", ("app.network.server_host",)),
    "conf_v6_list": (setting('probe_targets: ["77.88.8.8", "8.8.8.8"]', 'probe_targets: ["8.8.8.8", "2001:db8::1"]'),
                     "conf", ("app.routing.probe_targets",)),
    "conf_place": (put("/etc/awg-bot/agent/app.yaml"), "conf", ("/etc/awg-bot/agent/",)),
    "conf_stranger": (put(f"{DATA}/notes.txt"), "conf", (f"{DATA}/notes.txt",)),
    "bot": (put(ENV, "BOT_TOKEN=DUMMY\nADMIN_ID=0\n"), "bot", (f"{ENV}: BOT_TOKEN", f"{ENV}: ADMIN_ID")),
    "table": (setting("  table: 100 ", "  table: 223 "), "table", ("223",)),
    "table_word": (setting("  table: 100 ", "  table: DUMMY "), "table", ("app.routing.table",)),
    "no_main": (lambda h: h.drop(f"{AWG}/awg0.conf"), "iface", (f"{AWG}/awg0.conf",)),
    "gen_lost": (awg_state("AWG_GENERATION_TARGET=2\n"), "iface", (f"{interfaces.AWG_STATE}: AWG_GENERATION_APPLIED",)),
    "gen_odd": (awg_state("AWG_GENERATION_APPLIED=1001\n"), "iface", (f"{interfaces.AWG_STATE}: AWG_GENERATION_APPLIED",)),
    "window_half": (setting('migration_subnet_prefix: "" ', 'migration_subnet_prefix: "10.9.1" '), "iface",
                    ("app.awg.migration_interface",)),
    "slot_name": (lambda h: h.sql("UPDATE gateways SET link_if = 'awglink9' WHERE id = 2"), "iface", ("slot:2",)),
    "slot_number": (lambda h: h.sql("UPDATE gateways SET id = 16, link_if = 'awglink16' WHERE id = 2"), "iface", ("slot:16",)),
    "slot_named": (lambda h: (setting('gw_interface: "" ', 'gw_interface: "vpnlink" ')(h),
                              h.sql("UPDATE gateways SET link_if = 'vpnlink' WHERE id = 1")), "iface", ("link:vpnlink",)),
    "peer_wide": (peer("WIDEWIDEKEY=", "10.8.1.250/32, 192.168.7.0/24"), "iface", ("peer:awg0/WIDEWIDE",)),
    "peer_two_lines": (peer("LINES2=", "10.8.1.250/32\nAllowedIPs = 192.168.7.0/24"), "iface", ("peer:awg0/LINES2=",)),
    "peer_outside": (peer("OUTSIDE=", "10.77.0.2/32"), "iface", ("peer:awg0/OUTSIDE=",)),
    "peer_empty": (peer("NOTHING=", ""), "iface", ("peer:awg0/NOTHING=",)),
    "reset_day": (setting("monthly_reset_day: 1 ", "monthly_reset_day: 29 "), "conf", ("app.scheduler.monthly_reset_day",)),
    "reset_day_word": (setting("monthly_reset_day: 1 ", "monthly_reset_day: last "), "conf", ("app.scheduler.monthly_reset_day",)),
    "slot_first": (setting('gw_interface: "" ', 'gw_interface: "awglink7" '), "iface", ("slot:1",)),
    "dns_foreign": (lambda h: h.listen((RESOLVER, "named", 9)), "dns_busy", (f"{RESOLVER} named",)),
    "dns_any": (lambda h: h.listen(("0.0.0.0", "named", 9)), "dns_busy", ("0.0.0.0 named",)),
    "dns_shared_pid": (lambda h: h.listen((RESOLVER, "dnsmasq", DNSMASQ + 1)), "dns_busy", (f"{RESOLVER} dnsmasq",)),
    "dns_of_host": (put(f"{FACTS}/resolv", f"nameserver {RESOLVER}\n"), "dns_busy", (f"{RESOLVER} {common.DNS}",)),
    "dns_by_default": (put(f"{FACTS}/resolv", "# пусто\n"), "dns_busy", (f"{RESOLVER} {common.DNS}",)),
    "bot_stopped": (unit(awg_bot=("inactive", "enabled", 0)), "recovery", (common.BOT,)),
    "bot_disabled": (unit(awg_bot=("active", "disabled", 600)), "recovery", (common.BOT,)),
    "unread_iface": (put(f"{AWG}/awg0.conf", "DUMMY\n"), "read", None),
    "unread_units": (lambda h: h.drop(f"{FACTS}/listen"), "read", None),
}


@pytest.mark.parametrize("case", SERVER)
def test_each_reason_of_a_server_is_found_alone(at_host, case, capsys):
    do, code, what = SERVER[case]
    h = at_host("gateways")
    do(h)
    got = only(h)
    assert got[0] == code and (what is None or got[1] == what)
    assert main(["--root", str(h.root), "inspect", "--facts", FACTS]) == REFUSED
    said = capsys.readouterr()
    assert said.out.startswith(f"REFUSE={code}\n") and "DUMMY" not in said.out + said.err


def gw_file(name: str, text: str = "x"):
    return put(f"{GW}/{name}", text)


def plumbing(was: str, now: str):
    def do(h: Host) -> None:
        path = f"/etc/systemd/system/{common.PLUMBING}"
        h.put(path, (h.root / path[1:]).read_text(encoding="utf-8").replace(was, now))
    return do


GATEWAY = {
    "uplink": (gw_file("uplink.txn"), "uplink", (f"{GW}/uplink.txn",)),
    "update": (key("gw_upd", j(state="applying")), "update", ("gw_upd",)),
    "rekey": (gw_file("link.txn", j(state="back")), "rekey", (f"{GW}/link.txn",)),
    "join": (gw_file("join.json", j(state="pairing")), "join", (f"{GW}/join.json",)),
    "cfgtxn": (gw_file("link.next"), "cfgtxn", (f"{GW}/link.next",)),
    "cfgtxn_unit": (unit(awg_link_gw=("activating", "enabled", 0)), "cfgtxn", (common.PLUMBING,)),
    "people": (lambda h: h.sql("INSERT INTO clients (name, device_limit, created_at) VALUES ('a', 1, 'x')"), "unknown",
               ("rows:clients",)),
    "conf_place": (gw_file("dns/x"), "conf", (f"{GW}/dns/",)),
    "own_lists": (key("gw_own_fp", "ab" * 32), "conf", (f"{dnsmasq.D}/awg-gw-vpn-user.conf", f"{dnsmasq.D}/awg-gw-ru-user.conf")),
    "table": (plumbing("[Service]\n", "[Service]\nEnvironment=UPLINK_TABLE=254\n"), "table", ("254",)),
    "no_link": (lambda h: h.drop(f"{AWG}/awglink.conf"), "iface", (f"{AWG}/awglink.conf",)),
    "no_uplink": (gw_file("gateway.status", "UPLINK_IF=awg0\n"), "iface", (f"{AWG}/awg0.conf",)),
    "no_unit": (lambda h: h.drop(f"/etc/systemd/system/{common.PLUMBING}"), "iface", (common.PLUMBING,)),
    "unit_dir": (plumbing(AWG, "/etc/other"), "iface", (f"{common.PLUMBING}: ExecStart",)),
    "unit_link": (plumbing("LINK_IF=awglink", "LINK_IF=awglink2"), "iface", (f"{common.PLUMBING}: LINK_IF",)),
    "omv_opts": (put("/etc/default/dnsmasq", 'ENABLED=1\nDNSMASQ_OPTS="--dhcp-range=192.0.2.5,192.0.2.9"\n'), "omv", ("/etc/default/dnsmasq",)),
    "omv_main": (put("/etc/dnsmasq.conf", "interface=br0\n"), "omv", ("/etc/dnsmasq.conf",)),
    "omv_beside": (put(f"{dnsmasq.D}/bridge", "interface=br0\n"), "omv", (f"{dnsmasq.D}/bridge",)),
    "dns_foreign": (lambda h: h.listen((LAN, "named", 9)), "dns_busy", (f"{LAN} named",)),
    "bot_stopped": (unit(awg_bot=("failed", "enabled", 0)), "recovery", (common.BOT,)),
}


@pytest.mark.parametrize("case", GATEWAY)
def test_each_reason_of_a_gateway_is_found_alone(at_host, case):
    do, code, what = GATEWAY[case]
    h = at_host("gateway_host")
    do(h)
    assert only(h) == (code, what)


def test_every_reason_has_a_case():
    said = {code for _do, code, _what in (*SERVER.values(), *GATEWAY.values())} | {"moving", "pair", "space"}
    assert {code for code, _check in (*server.CHECKS, *admission.gateway.CHECKS)} <= said


# ── что не отказ ────────────────────────────────────────────────────────────

def test_a_free_port_and_files_nobody_reads_do_not_stop_a_gateway(at_host):
    h = at_host("gateway_host")
    for name in ("bridge~", ".bridge", "ubuntu-fan"):
        h.put(f"{dnsmasq.D}/{name}", "interface=br0\n")
    assert codes(h) == []
    h.put("/etc/dnsmasq.conf", "interface=br0\n")
    h.listen()
    assert codes(h) == [], "порт и так свободен — чужую службу не трогаем"


def test_a_service_that_was_here_before_is_fine_without_settings_of_its_own(at_host):
    """Так на живых шлюзах: dnsmasq стоял раньше 4.2.0, метки нет, а настроек, кроме наших, тоже нет."""
    h = at_host("gateway_host")
    h.drop(f"{GW}/dnsmasq.installed")
    h.put("/etc/default/dnsmasq", "#DNSMASQ_OPTS=\"--x\"\nENABLED=1\nDNSMASQ_OPTS=\"\"  # пусто\nDNSMASQ_EXCEPT=lo\n")
    assert codes(h) == []
    h.put(f"{dnsmasq.D}/bridge", "interface=br0\n")
    assert codes(h) == ["omv"]


@pytest.mark.parametrize("path, text", [
    ("/etc/dnsmasq.conf", "conf-dir=/srv/dnsmasq.d,*.conf\n"),
    ("/etc/default/dnsmasq", "CONFIG_DIR=/srv/dnsmasq.d,.dpkg-dist\n"),
    (f"{dnsmasq.D}/lan", None),
], ids=["conf-dir", "default-dir", "link"])
def test_settings_read_from_elsewhere_keep_the_shared_service(at_host, path, text):
    """Общую службу с чужими настройками перенос не выключает: на ней может держаться DHCP локальной сети."""
    h = at_host("gateway_host")
    if text is None:
        (h.root / path.lstrip("/")).symlink_to("../dnsmasq.d-available/lan")
    else:
        h.put(path, text)
    assert codes(h) == ["omv"]


def test_the_own_folder_named_by_the_package_is_not_foreign(at_host):
    h = at_host("gateway_host")
    h.put("/etc/dnsmasq.conf", "conf-dir=/etc/dnsmasq.d/,*.conf\n")
    h.put("/etc/default/dnsmasq", "ENABLED=1\nCONFIG_DIR=/etc/dnsmasq.d,.dpkg-dist,.dpkg-old,.dpkg-new\n")
    assert codes(h) == []


def test_an_empty_folder_of_copies_does_not_stop_a_gateway(at_host):
    h = at_host("gateway_host")
    copies = h.root / "var/lib/awg-bot/backups"
    copies.mkdir()
    assert codes(h) == []
    (copies / "x").touch()
    assert codes(h) == ["conf"]


def test_the_system_resolver_beside_is_not_the_shared_service(at_host):
    h = at_host("users")
    h.listen(("0.0.0.0", "dnsmasq", DNSMASQ))
    assert codes(h) == []
    h.put(f"{FACTS}/resolv", "nameserver 203.0.113.10\n")
    assert codes(h) == ["dns_busy"], "слушает все адреса — значит, и свой адрес хоста"


def test_a_slow_gateway_is_a_warning(at_host):
    h = at_host("gateways")
    h.key("gwupd_2", j(state="sent"))
    h.key("gwupd_1", j(state="done"))
    assert verdict(h) == ((), (("slot_update", ("2",)),))


def test_closing_ssh_is_said_before_the_question(at_host):
    h = at_host("users")
    h.setting("ssh_allow: []", 'ssh_allow: ["2001:db8::1"]')
    assert verdict(h) == ((), (("ssh_closed", ()),))
    h.setting('ssh_allow: ["2001:db8::1"]', 'ssh_allow: ["2001:db8::1", "192.0.2.7"]')
    assert verdict(h) == ((), ())


def test_a_drop_in_of_the_unit_is_a_warning(at_host):
    h = at_host("gateway_host")
    h.put(f"/etc/systemd/system/{common.PLUMBING}.d/mine.conf", "[Service]\n")
    assert verdict(h) == ((), (("drop_in", ("mine.conf",)),))


def test_a_peer_added_by_hand_may_already_be_gone(at_host):
    h = at_host("users")
    (number,) = h.sql_one(DEVICE)
    h.sql(f"UPDATE devices SET public_key = 'DUMMYgone=' WHERE id = {number}")
    h.iface("awg0", [])
    h.sql(f"UPDATE devices SET private_key = NULL WHERE id <> {number}")
    assert only(h) == ("iface", (f"device:{number}",))
    h.sql(f"UPDATE devices SET private_key = NULL WHERE id = {number}")
    assert codes(h) == []


def test_a_stranger_stays_only_on_an_address_of_his_own(at_host):
    """5.0.0 оставит на интерфейсе и чужой пир, но адрес устройства ему не отдаст, а на двоих один адрес не делит."""
    h = at_host("users")
    peer("DUMMYone=", "10.8.1.250/32")(h)
    peer("DUMMYprobe=", "169.254.88.7/32, 169.254.88.8/32")(h)
    assert codes(h) == [], "свободный адрес; зонды уйдут раньше сами"
    (address,) = h.sql_one("SELECT address FROM devices ORDER BY id LIMIT 1")
    peer("DUMMYtwo=", f"{address}/32")(h)
    peer("DUMMYsame=", "10.8.1.250/32")(h)
    assert only(h) == ("iface", ("peer:awg0/DUMMYtwo", "peer:awg0/DUMMYsam"))


def test_devices_that_swapped_addresses_in_the_file_are_no_strangers(at_host):
    """Пиры устройств 5.0.0 сверяет с базой сама."""
    h = at_host("users")
    con = sqlite3.connect(h.db)
    keys = [k for (k,) in con.execute("SELECT public_key FROM devices ORDER BY id")]
    con.close()
    h.iface("awg0", keys[::-1])
    assert codes(h) == []


@pytest.mark.parametrize("day, code", [("1", []), ("28", []), ("'28'", []), ("", []), ("0", ["conf"]), ("31", ["conf"])])
def test_the_day_of_the_reset_is_one_the_product_knows(at_host, day, code):
    h = at_host("users")
    h.setting("monthly_reset_day: 1 ", f"monthly_reset_day: {day} ")
    assert codes(h) == code


def test_own_lists_kept_aside_are_not_lost_ones(at_host):
    """При выключенном VPN-транзите 4.2.0 сама убирает их из каталога dnsmasq."""
    h = at_host("gateway_host")
    h.key("gw_own_fp", "ab" * 32)
    one, two = OWN
    h.put(f"{OWN_KEPT}/{one}", "")
    assert only(h) == ("conf", (f"{dnsmasq.D}/{two}",))
    h.put(f"{OWN_KEPT}/{two}", "")
    assert codes(h) == []


@pytest.mark.parametrize("name, files", [
    ("users", ("lan-feeds.tmp", "routing-tun_domains.tmp", "routing-home_domains.tmp", ".tz-adopted")), ("gateway_host", (".tz-adopted",))])
def test_scraps_of_the_old_release_are_not_strangers(at_host, name, files):
    h = at_host(name)
    for one in files:
        h.put(f"{DATA}/{one}", "x")
    assert codes(h) == []


# ── окно переезда ───────────────────────────────────────────────────────────

@pytest.fixture
def window(at_host) -> Host:
    h = at_host("users")
    h.setting('migration_interface: "" ', 'migration_interface: "awg1" ')
    h.setting('migration_subnet_prefix: "" ', 'migration_subnet_prefix: "10.9.1" ')
    h.iface("awg1", [], 444, "10.9.1.1/24", "DUMMYother=")
    h.put(interfaces.AWG_STATE, "AWG_GENERATION_APPLIED=2\nAWG_GENERATION_TARGET=3\n")
    return h


def test_a_window_made_by_hand_has_no_target(window):
    assert codes(window) == []
    window.put(interfaces.AWG_STATE, "AWG_GENERATION_APPLIED=2\n")
    assert codes(window) == []


@pytest.mark.parametrize("change, what", [
    ({"port": 443}, "ListenPort"), ({"key": KEY}, "PrivateKey"), ({"address": "10.9.2.1/24"}, "Address"),
    ({"address": "10.9.1.1/16"}, "Address"),
])
def test_a_window_must_stand_apart_from_the_main_interface(window, change, what):
    window.iface("awg1", [], **{"port": 444, "address": "10.9.1.1/24", "key": "DUMMYother=", **change})
    assert only(window) == ("iface", (f"{AWG}/awg1.conf: {what}",))


def test_a_window_needs_its_file_its_own_subnet_and_a_higher_target(window):
    window.put(interfaces.AWG_STATE, "AWG_GENERATION_APPLIED=2\nAWG_GENERATION_TARGET=2\n")
    assert only(window) == ("iface", (f"{interfaces.AWG_STATE}: AWG_GENERATION_TARGET",))
    window.setting('migration_subnet_prefix: "10.9.1" ', 'migration_subnet_prefix: "10.8.1" ')
    window.drop(f"{AWG}/awg1.conf")
    assert only(window)[1][1:] == ("app.awg.migration_subnet_prefix", f"{AWG}/awg1.conf")


# ── порядок, место, второй раз ──────────────────────────────────────────────

def test_the_version_is_asked_first_and_alone(at_host):
    h = at_host("pair_one_admin")
    h.put(host.CODE, '__version__ = "4.2.1"\n')
    assert only(h) == ("version", ("4.2.1",))
    h.drop(host.CODE)
    assert only(h) == ("version", (host.CODE,))


def test_a_broken_setting_file_or_role_stops_the_rest(at_host):
    h = at_host("users")
    h.put("/etc/awg-bot/conf/app.yaml", "role: relay\n")
    assert only(h) == ("role", ())
    h.put("/etc/awg-bot/conf/app.yaml", "role: 'DUMMY\n")
    code, what = only(h)
    assert code == "conf" and "DUMMY" not in what[0]


def test_reasons_go_in_order_and_the_rest_are_counted(at_host, capsys):
    h = at_host("gateways")
    h.systemd(awg_bot=("inactive", "enabled", 0))
    for n in range(7):
        h.key(f"strange{n}", "DUMMY")
    h.key("gw_join_2", j(id="a"))
    assert codes(h) == ["join", "unknown", "recovery"]
    h.key("gw_join_2", "")
    assert main(["--root", str(h.root), "inspect", "--facts", FACTS]) == REFUSED
    assert capsys.readouterr().out.splitlines() == [
        "REFUSE=unknown", *(f"WHAT=key:strange{n}" for n in range(5)), "HIDDEN=2", "MORE=1"]


def test_what_was_not_read_is_said_once(at_host):
    h = at_host("gateway_host")
    h.put(f"/etc/systemd/system/{common.PLUMBING}", "[Service]\nEnvironment=%h\n")
    assert codes(h) == ["read"], "юнит нужен трём проверкам"


def test_no_database_is_a_refusal_and_not_a_clean_host(at_host):
    h = at_host("users")
    h.drop(f"{DATA}/bot.db")
    assert codes(h) == ["read"]


def test_the_second_time_the_bot_is_stopped_by_us(at_host):
    h = at_host("users")
    h.systemd(awg_bot=("inactive", "enabled", 0))
    assert codes(h) == ["recovery"] and codes(h, BUILT) == []


@pytest.mark.parametrize("bot", [("active", "enabled", 600), ("activating", "enabled", 0), ("inactive", "enabled", 600)])
def test_a_bot_started_again_midway_is_a_refusal(at_host, bot):
    """Работая, он писал бы в базу, которую уже переносят, и записанное пропало бы молча."""
    h = at_host("users")
    h.systemd(awg_bot=bot)
    assert [(r.code, r.what) for r in verdict(h, BUILT).refusals] == [("recovery", ("started",))]
    h.systemd(awg_bot=("failed", "enabled", 0))
    assert codes(h, BUILT) == []


@pytest.fixture
def disks(monkeypatch):
    """Свободно на файловых системах: путь → (номер, байт)."""
    def run(**free: tuple[int, int]) -> None:
        at = {"/var/lib": "lib", "/opt": "opt", "/var/backups": "copies"}
        monkeypatch.setattr(host, "space", lambda _root, path: host.Space(*free[at[path]]))
    return run


def test_space_is_added_up_where_the_disk_is_one(at_host, disks):
    h = at_host("users")
    disks(lib=(1, 440 * MB), opt=(2, 400 * MB), copies=(3, 100 * MB))
    assert codes(h) == []
    disks(lib=(1, 440 * MB), opt=(1, 440 * MB), copies=(1, 440 * MB))
    code, (what,) = only(h)
    path, lacks = what.split()
    assert (code, path) == ("space", "/var/lib") and 10 < int(lacks) < 20
    h.systemd(awg_bot=("inactive", "enabled", 0))
    assert codes(h, BUILT) == [], "окружение и копия уже лежат"


def test_the_double_counts_what_it_holds_and_not_what_stays(at_host, disks):
    h = at_host("users")
    disks(lib=(1, 60 * MB), opt=(2, 400 * MB), copies=(3, 100 * MB))
    for stays in (f"{DATA}/backups/a", f"{DATA}/awg-src/a", "/opt/awg-bot/.u42-code/a"):
        h.put(stays, "x" * 12 * MB)
    assert codes(h) == []
    h.put(f"{BUILT}/a", "x" * 12 * MB)
    assert codes(h) == ["space"]
    h.systemd(awg_bot=("inactive", "enabled", 0))
    assert codes(h, BUILT) == []


# ── числа продукта ──────────────────────────────────────────────────────────

def test_limits_are_those_of_the_product():
    assert server.SLOTS == GATEWAYS_MAX.limits.hi == route.LAN_SLOT_MAX
    assert (common.RESET_DAYS[0], common.RESET_DAYS[-1]) == (RESET_DAY.limits.lo, RESET_DAY.limits.hi)
    assert server.TABLE_SPARE == route.SLOT_MAX and common.KERNEL_TABLES == route.KERNEL_TABLES


@pytest.mark.parametrize("number, fits", [(0, False), (1, True), (222, True), (223, False), (255, False), (256, True),
                                          (65505, True), (65506, False), (True, False), ("100", False)])
def test_a_table_leaves_the_kernel_its_own(number, fits):
    assert common.table(number, server.TABLE_SPARE) is fits
