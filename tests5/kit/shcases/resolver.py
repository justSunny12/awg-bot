"""Случаи install/awg-resolver-setup.sh: резолвер пользователей (свой экземпляр dnsmasq на <подсеть>.1)."""
from __future__ import annotations

from tests5.kit.shkit import Case, rule

S = "awg-resolver-setup.sh"
DIR = "/etc/awgbot-dns"
MAIN = DIR + "/dnsmasq.conf"
CONF = DIR + "/conf.d/awgbot-resolver.conf"
UNIT = "/etc/systemd/system/awgbot-dns.service"
DIG = rule("dig +time=3 +tries=1 +short @* example.com", out="198.51.100.34\n")
# чужие файлы системного dnsmasq: экземпляр их не читает, скрипт не трогает
FOREIGN = {"/etc/dnsmasq.d/ubuntu-fan": "bind-interfaces\n", "/etc/dnsmasq.conf": "cache-size=150\n"}


def conf(*addrs: str) -> str:
    return "# seed\n" + "".join(f"listen-address={a}\n" for a in addrs) + "no-resolv\n"


def taken(addr: str, name: str = "named", pid: int = 77) -> dict[str, object]:
    """Слушатель :53 на `addr` — по форме `ss -Hlnup`."""
    return rule("ss -Hlnup *", out=f'UNCONN 0 0 {addr}:53 0.0.0.0:* users:(("{name}",pid={pid},fd=5))\n')


CASES = [
    # первая установка рядом с чужими файлами системного dnsmasq: свои файлы и юнит, чужое не тронуто
    Case(S, "install.fresh", ("install", "10.8.1.1"), seed=dict(FOREIGN), rules=(DIG,)),
    Case(S, "install.again", ("install", "10.8.1.1"), pre=(("install", "10.8.1.1"),), rules=(DIG,)),
    # программы нет — пакет только с программой
    Case(S, "install.no-program", ("install", "10.8.1.1"), absent=("dnsmasq",), rules=(DIG,)),
    # dnsmasq --test отверг конфиг — прежний назад, отказ
    Case(S, "install.test-fails", ("install", "10.8.1.1"), seed={CONF: conf("10.9.1.1")},
         rules=(rule("dnsmasq --test *", rc=1, err="dnsmasq: bad option at line 3\n"),)),
    # порт 53 на нашем адресе держит чужой процесс — отказ с именем, свой прежний конфиг цел
    Case(S, "install.port-taken", ("install", "10.8.1.1"), seed={CONF: conf("10.9.1.1")},
         rules=(taken("10.8.1.1"),)),
    Case(S, "install.port-taken-first", ("install", "10.8.1.1"), rules=(taken("0.0.0.0", "dnsmasq"),)),
    # рестарт не прошёл — откат конфига
    Case(S, "install.restart-fails", ("install", "10.8.1.1"), seed={CONF: conf("10.9.1.1")},
         rules=(rule("systemctl restart awgbot-dns", rc=1, times=1),)),
    Case(S, "install.not-active", ("install", "10.8.1.1"),
         rules=(rule("systemctl is-active --quiet awgbot-dns", rc=3),)),
    Case(S, "plan", ("plan", "10.8.1.1"), seed=dict(FOREIGN)),
    Case(S, "add", ("add", "10.9.1.1"), seed={CONF: conf("10.8.1.1")}, rules=(DIG,)),
    Case(S, "add.known", ("add", "10.8.1.1"), seed={CONF: conf("10.8.1.1")}),
    # конфига нет — add становится install (exec себя)
    Case(S, "add.no-conf", ("add", "10.9.1.1"), rules=(DIG,)),
    Case(S, "remove", ("remove", "10.8.1.1"), seed={CONF: conf("10.8.1.1", "10.9.1.1")}),
    Case(S, "remove.last", ("remove", "10.8.1.1"), seed={CONF: conf("10.8.1.1")}),
    Case(S, "remove.unknown", ("remove", "10.7.7.7"), seed={CONF: conf("10.8.1.1")}),
    Case(S, "status", ("status",), seed={CONF: conf("10.8.1.1", "10.9.1.1")}),
    Case(S, "status.inactive", ("status",), seed={CONF: conf("10.8.1.1")},
         rules=(rule("systemctl is-active --quiet awgbot-dns", rc=3),)),
    Case(S, "bad-addr", ("install", "10.8.1"),),
    Case(S, "usage", ()),
    Case(S, "usage.unknown", ("bogus",)),
    Case(S, "help", ("--help",)),
]
