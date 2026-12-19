"""Интерфейсы AWG, юниты, порт DNS, версия и место вокруг установки 4.2.0.

Цена ошибки: устройство, чей пир «нашёлся» в первой секции из двух, или порт, «свободный» потому, что ss не ответил, —
перенос, после которого у людей нет VPN или DNS.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
from pathlib import Path

import pytest

from awgbot.upgrade42.errors import SourceError
from awgbot.upgrade42.source import conf, host, interfaces
from awgbot.upgrade42.source.db import Base
from awgbot.upgrade42.source.files import Tree

AWG = interfaces.CONF_DIR
KEY = "DUMMYPRIVATE="


@pytest.fixture
def put(tmp_path):
    def write(path: str, body: str) -> Path:
        at = tmp_path / "root" / path.lstrip("/")
        at.parent.mkdir(parents=True, exist_ok=True)
        at.write_text(body, encoding="utf-8")
        return at
    return write


@pytest.fixture
def tree(tmp_path) -> Tree:
    (tmp_path / "root").mkdir(exist_ok=True)
    return Tree(tmp_path / "root")


def _refused(call, *args) -> SourceError:
    with pytest.raises(SourceError) as e:
        call(*args)
    assert "DUMMY" not in str(e.value)
    return e.value


def _conf(public: list[str], head: str = "") -> str:
    return f"[Interface]\nPrivateKey = {KEY}\nAddress = 10.8.1.1/24\nListenPort = 443\n{head}" + "".join(
        f"\n[Peer]\nPublicKey = {p}\nPresharedKey = DUMMYPSK=\nAllowedIPs = 10.8.1.{i}/32\n"
        for i, p in enumerate(public, 2))


# ── файл интерфейса ─────────────────────────────────────────────────────────

def test_sections_and_repeated_addresses_add_up():
    got = interfaces.parse("/x.conf", (
        "# DUMMY\n[Interface]\nprivatekey=DUMMYPRIVATE=\nAddress = 10.8.1.1/24, 10.9.0.1/30   # два\nAddress=10.7.0.1/24\n"
        "ListenPort = 443\nJc = 4\nI1 = <b 0x01>\n\n[PEER]\nPublicKey = A=\nAllowedIPs = 10.8.1.2/32\n"
        "[Peer]\nPublicKey = B=\nAllowedIPs = 10.8.1.3/32, 192.168.1.0/24\nAllowedIPs = 10.1.0.0/16\nEndpoint = h:1\n"))
    assert got.addresses == ("10.8.1.1/24", "10.9.0.1/30", "10.7.0.1/24") and got.port == 443
    assert got.peers == (interfaces.Peer("A=", ("10.8.1.2/32",), ""),
                         interfaces.Peer("B=", ("10.8.1.3/32", "192.168.1.0/24", "10.1.0.0/16"), "h:1"))
    assert got.key_print == hashlib.sha256(KEY.encode()).hexdigest()[:16] and "DUMMY" not in repr(got)


def test_an_interface_without_port_and_peers_is_an_interface():
    got = interfaces.parse("/x.conf", f"[Interface]\nPrivateKey = {KEY}\n")
    assert (got.addresses, got.port, got.peers) == ((), None, ())


@pytest.mark.parametrize("text, code", [
    ("PrivateKey = DUMMY\n", "line 1"), ("[Interface]\nDUMMY\n", "line 2"), ("[Interface]\n[Other]\n", "line 2"),
    ("[Interface]\nAddress = 1.1.1.1/24\n", "privatekey"), ("", "privatekey"), ("[Interface]\nPrivateKey =\n", "privatekey"),
    ("[Interface]\nPrivateKey = DUMMYA\nPrivateKey = DUMMYB\n", "privatekey"),
    ("[Interface]\nPrivateKey = DUMMYA\nListenPort = 1\nListenPort = 1\n", "listenport"),
    ("[Interface]\nPrivateKey = DUMMYA\nListenPort = 70000\n", "listenport"),
    ("[Interface]\nPrivateKey = DUMMYA\nListenPort = 0\n", "listenport"),
    ("[Interface]\nPrivateKey = DUMMYA\nListenPort = off\n", "listenport"),
    ("[Interface]\nPrivateKey = DUMMYA\n[Peer]\nAllowedIPs = 10.0.0.1/32\n", "publickey"),
    ("[Interface]\nPrivateKey = DUMMYA\n[Peer]\nPublicKey = A=\nPublicKey = B=\n", "publickey"),
])
def test_a_crooked_interface_is_a_refusal_without_its_text(text, code):
    e = _refused(interfaces.parse, "/x.conf", text)
    assert (e.what, e.code) == ("/x.conf", code)


# ── сервер ──────────────────────────────────────────────────────────────────

def _keys(path: Path) -> dict[int, str]:
    con = sqlite3.connect(path)
    try:
        return dict(con.execute("SELECT id, public_key FROM devices"))
    finally:
        con.close()


def _server(path: Path, tree: Tree) -> interfaces.Server:
    with Base(path) as base:
        return interfaces.server(conf.read(tree), base, tree)


def test_a_server_is_its_interfaces_slots_and_generation(base420, tree, put):
    path = base420("gateways")
    put("/etc/awg-bot/conf/app.yaml", "routing: {gw_interface: awglink}\n")
    put(f"{AWG}/awg0.conf", _conf(list(_keys(path).values())))
    put(f"{AWG}/awglink.conf", _conf(["L1="]))
    put(interfaces.AWG_STATE, "# слова\nAWG_GENERATION_APPLIED=2\n")
    got = _server(path, tree)
    assert got.name == "awg0" and got.main.port == 443 and got.strays == ()
    assert (got.window_name, got.window_prefix, got.window) == ("", "", None)
    assert (got.gen_applied, got.gen_target, got.gw_interface) == ("2", None, "awglink")
    assert [(s.id, s.link_if, s.conf and s.conf.peers[0].public) for s in got.slots] == [
        (1, "awglink", "L1="), (2, "awglink2", None)]


def test_a_device_is_looked_for_in_its_own_interface(base420, edit, tree, put):
    path = base420("gateways")
    keys = _keys(path)
    edit(path, "UPDATE devices SET iface = 'awg0' WHERE id = 2", "UPDATE devices SET iface = 'awg1' WHERE id = 3",
         "UPDATE devices SET iface = 'awg1' WHERE id = 4")
    put("/etc/awg-bot/conf/app.yaml", "awg: {migration_interface: awg1, migration_subnet_prefix: 10.9.1}\n")
    put(f"{AWG}/awg0.conf", _conf([keys[1], keys[2], keys[4]]))
    put(f"{AWG}/awg1.conf", _conf([keys[3]]))
    got = _server(path, tree)
    assert got.strays == (4,), "пир чужого интерфейса — не его"
    assert (got.window_name, got.window_prefix, len(got.window.peers)) == ("awg1", "10.9.1", 1)


def test_without_the_file_of_the_interface_every_device_is_astray(base420, tree, put):
    path = base420("gateways")
    put("/etc/awg-bot/conf/app.yaml", "awg: {conf_dir: /srv/awg/, interface: awg7, migration_subnet_prefix: 10.9.1}\n")
    put(f"{AWG}/awg0.conf", _conf(list(_keys(path).values())))
    got = _server(path, tree)
    assert got.main is None and sorted(got.strays) == sorted(_keys(path)) and got.gen_applied is None
    assert (got.window_name, got.window_prefix) == ("", "10.9.1"), "окно, заданное наполовину, видно"
    put("/srv/awg/awg7.conf", _conf(list(_keys(path).values())))
    assert _server(path, tree).strays == ()


@pytest.mark.parametrize("app", ["awg: {interface: ../../x}", "awg: {interface: ..}", "awg: {interface: a/b}",
                                 "awg: {conf_dir: etc/awg}", "awg: {conf_dir: /etc/../root}", "awg: {conf_dir: ''}",
                                 "awg: {migration_interface: 'awg1 x'}"])
def test_a_name_that_is_not_a_name_never_becomes_a_path(base420, tree, put, app):
    put("/etc/awg-bot/conf/app.yaml", app + "\n")
    _refused(_server, base420("clean"), tree)


# ── шлюз ────────────────────────────────────────────────────────────────────

UNIT = """[Unit]
After=network-online.target
[Service]
Environment=CLIENT_SUBNET=10.8.1.0/24
Environment=LINK_IF=awglink
Environment="ADMIN_IPS=10.8.1.2 10.8.1.3"
Environment=GATEWAY_PREV_PUBKEY=
EnvironmentFile=-/etc/awg-gw/firewall.env
ExecStart=/usr/local/sbin/routing-gw-setup.sh --apply /etc/amnezia/amneziawg/awglink.conf
"""


def test_a_gateway_is_its_link_its_uplink_and_the_unit(tree, put):
    put("/etc/awg-bot/conf/app.yaml", "role: gateway\n")
    put(f"{AWG}/awglink.conf", _conf(["S="]))
    put(f"{AWG}/awg5.conf", _conf(["U="]))
    put(interfaces.GW_STATUS, "UPLINK_IF=awg5\n")
    put("/etc/systemd/system/awg-link-gw.service", UNIT)
    got = interfaces.gateway(conf.read(tree), tree)
    assert (got.link_name, got.link.peers[0].public, got.uplink_name, got.uplink.peers[0].public) == (
        "awglink", "S=", "awg5", "U=")
    assert got.unit_env == {"CLIENT_SUBNET": "10.8.1.0/24", "LINK_IF": "awglink", "ADMIN_IPS": "10.8.1.2 10.8.1.3",
                            "GATEWAY_PREV_PUBKEY": ""}
    assert got.unit_conf == f"{AWG}/awglink.conf" and got.drop_ins == ()
    assert "CLIENT_SUBNET" not in repr(got), "прежние выпуски держали здесь закрытый ключ"


@pytest.mark.parametrize("lines, want", [
    (["A=1 B=2", "'C=3 4'", '"D=5" "E=6"', "F="], {"A": "1", "B": "2", "C": "3 4", "D": "5", "E": "6", "F": ""}),
    (["A=1", "A=2"], {"A": "2"}), (["A=1", "", "B=2"], {"B": "2"}), (["A=b=c"], {"A": "b=c"}),
])
def test_every_variable_of_the_unit_is_taken_as_systemd_takes_it(tree, put, lines, want):
    put("/etc/awg-bot/conf/app.yaml", "role: gateway\n")
    put("/etc/systemd/system/awg-link-gw.service", "[Service]\n" + "".join(f"Environment = {x}\n" for x in lines))
    put("/etc/systemd/system/awg-link-gw.service.d/override.conf", "[Service]\nEnvironment=A=9\n")
    put("/etc/systemd/system/awg-link-gw.service.d/note.txt", "")
    got = interfaces.gateway(conf.read(tree), tree)
    assert got.unit_env == want and got.drop_ins == ("override.conf",)


@pytest.mark.parametrize("value", ["DUMMY", '"A=DUMMY', "A=1 DUMMY", "A=%i", "A=a\\x20b", "1A=DUMMY"])
def test_a_variable_that_is_not_understood_is_a_refusal(tree, put, value):
    put("/etc/awg-bot/conf/app.yaml", "role: gateway\n")
    put("/etc/systemd/system/awg-link-gw.service", f"[Service]\nEnvironment={value}\n")
    assert _refused(interfaces.gateway, conf.read(tree), tree).code == "line 2"


def test_settings_of_a_gateway_go_before_its_findings(tree, put):
    put("/etc/awg-bot/conf/app.yaml",
        "gateway: {link_interface: lnk, uplink_interface: up, conf_dir: /srv, unit: own.service}\n")
    put(interfaces.GW_STATUS, "UPLINK_IF=awg5\n")
    put("/srv/up.conf", _conf(["U="]))
    got = interfaces.gateway(conf.read(tree), tree)
    assert (got.link_name, got.link, got.uplink_name, got.uplink.path) == ("lnk", None, "up", "/srv/up.conf")
    assert got.unit_env is None and got.unit_conf == ""
    put("/etc/systemd/system/own.service", UNIT)
    assert interfaces.gateway(conf.read(tree), tree).unit_env["LINK_IF"] == "awglink"
    put("/etc/awg-bot/conf/app.yaml", "gateway: {unit: ../../../tmp/x.service}\n")
    _refused(interfaces.gateway, conf.read(tree), tree)


def test_a_spoiled_mark_is_not_an_absent_one(base420, tree, put):
    put("/etc/awg-bot/conf/app.yaml", "role: gateway\n")
    put(interfaces.GW_STATUS, "UPLINK_IF=awg5\nUPLINK_IF=awg6\n")
    assert _refused(interfaces.gateway, conf.read(tree), tree).what == interfaces.GW_STATUS
    for name in ("AWG_GENERATION_APPLIED", "AWG_GENERATION_TARGET"):
        put(interfaces.AWG_STATE, f"{name}=2\n{name}=3\n")
        assert _refused(_server, base420("clean"), tree).code == name


def test_an_unknown_uplink_is_an_empty_name(tree, put):
    put("/etc/awg-bot/conf/app.yaml", "role: gateway\n")
    got = interfaces.gateway(conf.read(tree), tree)
    assert (got.uplink_name, got.uplink) == ("", None)


# ── ответы системы ──────────────────────────────────────────────────────────

ANSWERS = "/answers"
BOT = "MainPID=812\nId=awg-bot.service\nNames=awg-bot.service\nLoadState=loaded\nActiveState=active\nFragmentPath=/etc/systemd/system/awg-bot.service\nUnitFileState=enabled\n"
GONE = "MainPID=0\nId=dnsmasq.service\nNames=dnsmasq.service\nLoadState=not-found\nActiveState=inactive\nFragmentPath=\nUnitFileState=\n"


def test_units_are_told_in_the_words_of_systemd(tree, put):
    put(f"{ANSWERS}/units", f"{BOT}\n{GONE}")
    got = host.units(tree, ANSWERS, ("awg-bot.service", "dnsmasq.service"))
    assert got["awg-bot.service"] == host.Unit("awg-bot.service", "loaded", "active", "enabled",
                                               "/etc/systemd/system/awg-bot.service", 812)
    assert (got["dnsmasq.service"].load, got["dnsmasq.service"].pid) == ("not-found", 0)


@pytest.mark.parametrize("text", ["", BOT, f"{BOT}\n{GONE}".replace("ActiveState=inactive\n", ""),
                                  f"{BOT}\n{GONE}".replace("MainPID=0", "MainPID=")])
def test_a_unit_without_a_whole_answer_is_a_refusal(tree, put, text):
    put(f"{ANSWERS}/units", text)
    _refused(host.units, tree, ANSWERS, ("awg-bot.service", "dnsmasq.service"))


# снято с Ubuntu 24.04 (systemd 255): у таймера и сокета `MainPID` нет, псевдониму отвечает основное имя
LIVE = """Id=systemd-journald.socket
Names=systemd-journald.socket
LoadState=loaded
ActiveState=active
FragmentPath=/usr/lib/systemd/system/systemd-journald.socket
UnitFileState=static

Id=no-such.timer
Names=no-such.timer
LoadState=not-found
ActiveState=inactive
FragmentPath=
UnitFileState=

MainPID=447
Id=systemd-resolved.service
Names=systemd-resolved.service dbus-org.freedesktop.resolve1.service
LoadState=loaded
ActiveState=active
FragmentPath=/usr/lib/systemd/system/systemd-resolved.service
UnitFileState=enabled
"""


def test_a_real_answer_about_a_socket_a_timer_and_an_alias(tree, put):
    put(f"{ANSWERS}/units", LIVE)
    asked = ("systemd-journald.socket", "no-such.timer", "dbus-org.freedesktop.resolve1.service")
    got = host.units(tree, ANSWERS, asked)
    assert [(u.active, u.load, u.pid) for u in got.values()] == [
        ("active", "loaded", 0), ("inactive", "not-found", 0), ("active", "loaded", 447)]
    assert tuple(got) == asked and got[asked[2]].name == "systemd-resolved.service"
    put(f"{ANSWERS}/units", LIVE.replace("MainPID=447\n", ""))
    _refused(host.units, tree, ANSWERS, asked)


def test_a_question_that_was_not_asked_is_not_a_no(tree):
    for call, args in ((host.units, (("a.service",),)), (host.listeners, ())):
        assert _refused(call, tree, ANSWERS, *args).why == "missing"


def test_a_real_answer_about_the_dns_port(tree, put):
    """Снято с Ubuntu 24.04: столбцы выровнены пробелами, в хвосте строки — тоже."""
    put(f"{ANSWERS}/listen", (
        'udp UNCONN 0      0          127.0.0.54:53 0.0.0.0:* users:(("systemd-resolve",pid=447,fd=18))\n'
        'tcp LISTEN 0      4096    127.0.0.53%lo:53 0.0.0.0:* users:(("systemd-resolve",pid=447,fd=17))\n'
        'tcp LISTEN 0      64     192.168.104.11:53 0.0.0.0:* users:(("python3",pid=686,fd=4))         \n'))
    assert [(x.proto, x.address, x.holders) for x in host.listeners(tree, ANSWERS)] == [
        ("udp", "127.0.0.54", (("systemd-resolve", 447),)), ("tcp", "127.0.0.53", (("systemd-resolve", 447),)),
        ("tcp", "192.168.104.11", (("python3", 686),))]


def test_listeners_are_told_with_their_holders(tree, put):
    put(f"{ANSWERS}/listen", (
        'udp   UNCONN 0      0            10.8.1.1:53        0.0.0.0:*    users:(("dnsmasq",pid=77,fd=4))\n'
        'udp   UNCONN 0      0      127.0.0.53%lo:53        0.0.0.0:*    users:(("systemd-resolve",pid=5,fd=13),("x y",pid=6,fd=1))\n'
        'tcp   LISTEN 0      32              [::]:53           [::]:*\n'))
    assert host.listeners(tree, ANSWERS) == (
        host.Listener("udp", "10.8.1.1", 53, (("dnsmasq", 77),)),
        host.Listener("udp", "127.0.0.53", 53, (("systemd-resolve", 5), ("x y", 6))),
        host.Listener("tcp", "::", 53, ()))
    put(f"{ANSWERS}/listen", "")
    assert host.listeners(tree, ANSWERS) == ()
    put(f"{ANSWERS}/listen", "Error: cannot open netlink\n")
    _refused(host.listeners, tree, ANSWERS)


# ── версия и место ──────────────────────────────────────────────────────────

def test_the_version_is_read_and_not_run(tree, put, tmp_path):
    assert host.version(tree) is None
    put(host.CODE, '"""4.1.0"""\n# __version__ = "1.0.0"\n__version__ = "4.2.0"   # выпуск\n')
    assert host.version(tree) == "4.2.0"
    for body in ("", '__version__ = open("x").read()\n', '__version__ = "1"\n__version__ = "2"\n'):
        put(host.CODE, body)
        _refused(host.version, tree)


def test_the_size_of_a_copy_counts_everything_but_the_skipped(tmp_path, put):
    root = tmp_path / "root"
    put("/opt/a", "x" * 10)
    put("/opt/in/b", "x" * 100)
    put("/opt/.venvs/new/c", "x" * 1000)
    put("/opt/log", "x" * 10000)
    (root / "opt" / "to").symlink_to(root / "opt" / "log")
    (root / "opt" / "todir").symlink_to(root / "opt" / ".venvs")

    def disk(*names: str) -> int:
        """Сколько занято на диске: мелкий файл — блок целиком, длина его не выдаёт."""
        stats = [(root / "opt" / n).lstat() for n in names]
        return sum(max(s.st_size, s.st_blocks * 512) for s in stats)
    kept = ("a", "in", "in/b", ".venvs", "to", "todir")
    assert host.size(root, "/opt") == disk(*kept, ".venvs/new", ".venvs/new/c", "log")
    assert host.size(root, "/opt", ("/opt/.venvs/new", "/opt/log")) == disk(*kept)
    assert host.size(root, "/opt/a") == disk("a") > 10 and host.size(root, "/opt/none") == 0


def test_a_sparse_file_is_counted_by_its_length(tmp_path, put):
    at = put("/opt/hole", "")
    os.truncate(at, 1 << 20)
    assert host.size(tmp_path / "root", "/opt/hole") >= 1 << 20


@pytest.mark.skipif(os.geteuid() == 0, reason="root читает и закрытое")
def test_a_directory_that_cannot_be_counted_is_a_refusal(tmp_path, put):
    at = put("/opt/in/b", "x").parent
    at.chmod(0)
    try:
        _refused(host.size, tmp_path / "root", "/opt")
    finally:
        at.chmod(0o700)


def test_space_is_that_of_the_nearest_existing_parent(tmp_path, put):
    put("/var/x", "")
    root = tmp_path / "root"
    got = host.space(root, "/var/lib/awg-u42/stage")
    assert got.device == (root / "var").stat().st_dev and got.free > 0
