"""Случаи install/awg-admin-dns-setup.sh: резолвер администратора (имена SMB локальных сетей)."""
from __future__ import annotations

from tests5.kit.shkit import Case, rule

S = "awg-admin-dns-setup.sh"
DIR = "/etc/awgbot-admin-dns"
CONF = f"{DIR}/dnsmasq.conf"
UNIT = "/etc/systemd/system/awgbot-admin-dns.service"


def conf(up: str) -> str:
    return (f"listen-address=10.255.53.53\nbind-interfaces\nport=53\nno-resolv\nno-hosts\nserver={up}\n"
            "pid-file=<R>/run/awgbot-admin-dns.pid\ncache-size=1000\nconf-dir=<R>/etc/awgbot-admin-dns/records.d,*.conf\n")


CASES = [
    Case(S, "install.fresh", ("install", "10.8.1.1")),
    # тот же конфиг и юнит, служба жива — без рестарта
    Case(S, "install.unchanged", ("install", "10.8.1.1"), pre=(("install", "10.8.1.1"),)),
    Case(S, "install.upstream-changed", ("install", "10.9.1.1"), seed={CONF: conf("10.8.1.1"), UNIT: "[Unit]\n"}),
    # первый раз, dnsmasq отверг конфиг — всё своё прочь
    Case(S, "install.test-fails-first", ("install", "10.8.1.1"),
         rules=(rule("dnsmasq --test *", rc=1),)),
    # не поднялся при прежнем конфиге — прежний назад и рестарт на нём
    Case(S, "install.restart-fails", ("install", "10.9.1.1"), seed={CONF: conf("10.8.1.1")},
         rules=(rule("systemctl restart awgbot-admin-dns", rc=1, times=1),)),
    Case(S, "install.lock-busy", ("install", "10.8.1.1"), rules=(rule("flock -w 60 9", rc=1),)),
    Case(S, "install.no-dnsmasq", ("install", "10.8.1.1"), absent=("dnsmasq",)),
    Case(S, "plan", ("plan", "10.8.1.1")),
    Case(S, "status", ("status",), seed={CONF: conf("10.8.1.1"), f"{DIR}/records.d/awg-smb.conf": "ptr-record=x\n"}),
    Case(S, "status.absent", ("status",), rules=(rule("systemctl is-active --quiet awgbot-admin-dns", rc=3),)),
    Case(S, "remove", ("remove",), seed={CONF: conf("10.8.1.1"), UNIT: "[Unit]\n"}, links=("awgadmdns",)),
    Case(S, "bad-admin-addr", ("install", "10.8.1.1"), env={"ADMIN_ADDR": "10.255.53"}),
    Case(S, "usage", ("bogus",)),
    Case(S, "usage.empty", ()),
    Case(S, "help", ("--help",)),
]
