"""Случаи install/awg-resolver-setup.sh: резолвер пользователей (dnsmasq на <подсеть>.1)."""
from __future__ import annotations

from tests5.kit.shkit import Case, rule

S = "awg-resolver-setup.sh"
CONF = "/etc/dnsmasq.d/awgbot-resolver.conf"
BASE = "/etc/dnsmasq.d/awgbot-base.conf"
UNITS = rule("systemctl list-unit-files", out="dnsmasq.service enabled enabled\n")
DIG = rule("dig +time=3 +tries=1 +short @* example.com", out="198.51.100.34\n")


def conf(*addrs: str) -> str:
    return "# seed\n" + "".join(f"listen-address={a}\n" for a in addrs) + "no-resolv\n"


CASES = [
    # первая установка: пакета нет — apt, метка «ставили мы»; конфиг обвязки приведён под резолвер
    Case(S, "install.fresh", ("install", "10.8.1.1"),
         seed={BASE: "bind-interfaces\nlisten-address=10.8.1.1\nlisten-address=10.255.53.1\ncache-size=10000\n",
               "/etc/dnsmasq.d/ubuntu-fan": "bind-interfaces\n"},
         rules=(DIG,)),
    Case(S, "install.again", ("install", "10.8.1.1"), pre=(("install", "10.8.1.1"),), rules=(UNITS, DIG)),
    # dnsmasq --test отверг конфиг — прежний назад, отказ
    Case(S, "install.test-fails", ("install", "10.8.1.1"), seed={CONF: conf("10.9.1.1")},
         rules=(UNITS, rule("dnsmasq --test *", rc=1, err="dnsmasq: bad option at line 3\n"))),
    # рестарт не прошёл — откат конфига и конфига обвязки
    Case(S, "install.restart-fails", ("install", "10.8.1.1"),
         seed={CONF: conf("10.9.1.1"), BASE: "bind-interfaces\n"},
         rules=(UNITS, rule("systemctl restart dnsmasq", rc=1, times=1))),
    Case(S, "install.not-active", ("install", "10.8.1.1"),
         rules=(UNITS, rule("systemctl is-active --quiet dnsmasq", rc=3))),
    Case(S, "plan", ("plan", "10.8.1.1"), seed={BASE: "bind-interfaces\n"}),
    Case(S, "add", ("add", "10.9.1.1"), seed={CONF: conf("10.8.1.1")}, rules=(UNITS, DIG)),
    Case(S, "add.known", ("add", "10.8.1.1"), seed={CONF: conf("10.8.1.1")}),
    # конфига нет — add становится install (exec себя)
    Case(S, "add.no-conf", ("add", "10.9.1.1"), rules=(UNITS, DIG)),
    Case(S, "remove", ("remove", "10.8.1.1"), seed={CONF: conf("10.8.1.1", "10.9.1.1")}),
    Case(S, "remove.last", ("remove", "10.8.1.1"), seed={CONF: conf("10.8.1.1")}),
    Case(S, "remove.unknown", ("remove", "10.7.7.7"), seed={CONF: conf("10.8.1.1")}),
    Case(S, "dropin", ("dropin",), seed={CONF: conf("10.8.1.1")}),
    Case(S, "dropin.same", ("dropin",), seed={CONF: conf("10.8.1.1")}, pre=(("dropin",),)),
    Case(S, "dropin.no-resolver", ("dropin",)),
    Case(S, "status", ("status",), seed={CONF: conf("10.8.1.1", "10.9.1.1")}),
    Case(S, "status.inactive", ("status",), seed={CONF: conf("10.8.1.1")},
         rules=(rule("systemctl is-active --quiet dnsmasq", rc=3),)),
    Case(S, "bad-addr", ("install", "10.8.1"),),
    Case(S, "usage", ()),
    Case(S, "usage.unknown", ("bogus",)),
    Case(S, "help", ("--help",)),
]
