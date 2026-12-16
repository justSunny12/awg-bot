"""Случаи install/routing-host-setup.sh: обвязка сервера AWG под VPN-транзит."""
from __future__ import annotations

from tests5.kit.shcases.resolver import MAINPID, bound, line, sys_seed
from tests5.kit.shkit import Case, rule

S = "routing-host-setup.sh"
RESOLVER = "/etc/awgbot-dns/conf.d/awgbot-resolver.conf"
INTERCEPT = "/etc/awgbot-dns/conf.d/awgbot-intercept.conf"
UNIT = "/etc/systemd/system/awg-bot-routing.service"
NET = "10.8.1.0/24"

# свой экземпляр (скрипт резолвера, вход intercept) занял адрес перехвата
UNITS = (MAINPID, bound("10.255.53.1"))
# своё у экземпляра, заведённого только под перехват: главный файл, юнит, файл перехвата (файла резолвера нет)
OWN_DNS = {"/etc/awgbot-dns/dnsmasq.conf": "# seed\n", "/etc/systemd/system/awgbot-dns.service": "# seed\n",
           INTERCEPT: "listen-address=10.255.53.1\nno-resolv\n"}
SYS_HELD = (MAINPID, rule("ss -Hlnup *", out=line("10.255.53.1", ("dnsmasq", 812)), times=2), bound("10.255.53.1"))
# остатки прежних выпусков (их убирает программа переноса): скрипт их не трогает
OLD_NAT = rule("iptables -t nat -S PREROUTING",
               out=f"-P PREROUTING ACCEPT\n-A PREROUTING -s {NET} -p udp -m udp --dport 53 -j DNAT "
                   "--to-destination 10.255.53.1:53\n")
OLD_RULES = (
    OLD_NAT,
    rule(f"iptables -t nat -C PREROUTING -s {NET} -p udp --dport 53 -j DNAT --to-destination 10.255.53.1:53", times=1),
    rule(f"iptables -t nat -C PREROUTING -s {NET} -d 10.255.53.53 -p udp --dport 53 -j RETURN", times=1),
    rule(f"iptables -t filter -C FORWARD -s {NET} -p tcp --dport 853 -j REJECT --reject-with tcp-reset", times=2),
    rule(f"iptables -t nat -C POSTROUTING -s {NET} -j MASQUERADE", times=1),
    rule(f"iptables -t nat -C POSTROUTING -s {NET} -o awg0 -j ACCEPT", times=1),
    rule(f"iptables -t nat -C POSTROUTING -s {NET} -o awglink -j ACCEPT", times=1),
)
STALE_ROUTE = rule(f"ip route show {NET}", out=f"{NET} via 192.0.2.1 dev eth0\n{NET} dev awg0 proto kernel scope link\n")
SYSCTL = {"/proc/sys/net/ipv4/ip_forward": "0\n", "/proc/sys/net/ipv4/conf/all/rp_filter": "1\n",
          "/proc/sys/net/ipv4/conf/default/rp_filter": "0\n"}
# значения обвязки — окружением от core
VALUES = {"CLIENT_SUBNET": NET, "CLIENT_DNS_ADDR": "1.1.1.1", "CLIENT_DNS2_ADDR": "9.9.9.9",
          "ADMIN_DNS": "10.255.53.53", "AWG_IF": "awg0"}
FACADE = {**VALUES, "CLIENT_DNS_ADDR": "10.66.66.1"}
# журнал возврата на прежнюю версию (обновление оборвалось между переносом кода и его возвратом) и на месте
# скрипта резолвера в каталоге установки — подставной: оставляет метку и выходит кодом 7 (исполнять его нельзя)
PREV_RETURN = "/var/lib/awg-core/prev-return"
RESOLVER_COPY = "/opt/awg-bot/install/awg-resolver-setup.sh"
RESOLVER_MARK = "/run/resolver-called"
HELD = {PREV_RETURN: "WHO=update\nVERSION=5.0.1\nPREV=5.0.0\n",
        RESOLVER_COPY: (f"#!/bin/sh\necho \"$*\" >> <R>{RESOLVER_MARK}\nexit 7\n", 0o755)}
DUMMY = {**VALUES, "CLIENT_DNS_ADDR": "10.255.53.1"}

CASES = [
    # резолвера пользователей нет — dummy-интерфейс, свой экземпляр слушает его адрес (intercept); остатки
    # прежних правил снимаются, чужой маршрут до подсети — прочь, ip_forward и rp_filter
    Case(S, "apply.dummy", ("--apply",), env=VALUES, seed=SYSCTL,
         rules=(*UNITS, STALE_ROUTE, *OLD_RULES)),
    # системная служба dnsmasq прежних установок держит адрес перехвата: снос (случай 1) — только по слову
    # развёртывания из бота; без него (загрузка, руками) — отказ, служба не тронута
    Case(S, "apply.system-dnsmasq", ("--apply",), env={**VALUES, "DNS_TAKEOVER": "1"}, seed=sys_seed(812),
         rules=SYS_HELD),
    Case(S, "apply.system-dnsmasq-no-word", ("--apply",), env=VALUES, seed=sys_seed(812), rules=SYS_HELD),
    # резолвер пользователей слушает .1: перехват на него, dummy не нужен, файла перехвата нет (unintercept)
    Case(S, "apply.resolver", ("--apply",),
         env=VALUES, seed={RESOLVER: "listen-address=10.8.1.1\nbind-interfaces\n",
               "/proc/sys/net/ipv4/ip_forward": "1\n"},
         links=("awgdns0",),
         rules=(MAINPID, bound("10.8.1.1"),
                rule("nft -j list table inet awg_bot_guard", out='{"nftables": [{"rule": {"expr": [{"masquerade": null}]}}]}\n'),
                rule(f"iptables -t filter -C INPUT -s {NET} -d 10.8.1.1 -p udp --dport 53 -j ACCEPT"),
                rule(f"ip route show {NET}", out=f"{NET} dev awg0 proto kernel scope link\n"))),
    # фасадный адрес из конфигов устройств (dns1 = 10.*): второй адрес на dummy, его INPUT
    Case(S, "apply.facade", ("--apply",), env=FACADE,
         links=("awgdns0",),
         rules=(MAINPID, bound("10.255.53.1", "10.66.66.1"),
                rule("ip addr show awgdns0", out="3: awgdns0: <BROADCAST,NOARP,UP>\n    inet 10.255.53.1/32 scope global awgdns0\n"))),
    # копия в /usr/local/sbin (её зовёт юнит на загрузке): скрипт резолвера — из каталога установки
    Case(S, "apply.sbin", ("--apply",), env=VALUES, seed=SYSCTL, rules=(*UNITS, STALE_ROUTE, *OLD_RULES), place="sbin"),
    # то же при лежащем журнале возврата: в каталоге установки может быть смесь версий — скрипт резолвера не
    # исполняется и не ищется, остальное ставится
    Case(S, "apply.sbin-held", ("--apply",), env=VALUES, seed={**SYSCTL, **HELD},
         rules=(STALE_ROUTE, *OLD_RULES), place="sbin"),
    # смесь без install/ (обрыв до его копирования): не отказ
    Case(S, "apply.sbin-held.no-install", ("--apply",), env=VALUES, seed={**SYSCTL, PREV_RETURN: HELD[PREV_RETURN]},
         rules=(STALE_ROUTE, *OLD_RULES), place="sbin-alone"),
    Case(S, "plan.sbin-held", (), env=VALUES, seed=HELD, rules=(STALE_ROUTE, *OLD_RULES), place="sbin"),
    # скрипта резолвера нет — адрес перехвата слушать некому: отказ кодом 1
    Case(S, "apply.no-resolver-script", ("--apply",), env={**VALUES, "RESOLVER_SETUP": "<T>/none/awg-resolver-setup.sh"}),
    Case(S, "apply.nft-refuses", ("--apply",), env=VALUES,
         rules=(*UNITS, rule("nft -f -", rc=1, err="Error: syntax error\n"))),
    Case(S, "plan", (), env=VALUES, rules=(STALE_ROUTE, *OLD_RULES)),
    Case(S, "install-unit", ("--install-unit",), env=VALUES),
    Case(S, "dns-table.with-unit", ("--dns-table",), env={**VALUES, "AWG_ROUTING_LOCK_WAIT": "30"},
         seed={UNIT: "[Unit]\n"}, rules=OLD_RULES),
    Case(S, "dns-table.no-unit", ("--dns-table",), env=VALUES),
    # подсеть сменилась: разрешение входа :53 ставится новой до таблицы, прежней (её называет
    # стоящая таблица) снимается после
    Case(S, "dns-table.moved", ("--dns-table",), env=VALUES, seed={UNIT: "[Unit]\n"},
         rules=(rule("nft list table inet awg_bot_dns",
                     out="table inet awg_bot_dns {\n\tchain dns_intercept {\n\t\tip saddr 10.7.1.0/24 meta l4proto "
                         "{ tcp, udp } th dport 53 dnat ip to 10.255.53.1:53\n\t}\n}\n"),
                rule("iptables -t filter -C INPUT -s 10.7.1.0/24 -d 10.255.53.1 -p udp --dport 53 -j ACCEPT", times=1),
                rule("iptables -t filter -C INPUT -s 10.7.1.0/24 -d 10.255.53.1 -p tcp --dport 53 -j ACCEPT", times=1))),
    Case(S, "dns-table.lock-busy", ("--dns-table",), env={**VALUES, "AWG_ROUTING_LOCK_WAIT": "x"},
         seed={UNIT: "[Unit]\n"}, rules=(rule("flock -w 120 9", rc=1),)),
    Case(S, "dns-table.nft-refuses", ("--dns-table",), env=VALUES, seed={UNIT: "[Unit]\n"},
         rules=(rule("nft -f -", rc=1),)),
    Case(S, "rollback", ("--rollback",),
         env=VALUES, seed={UNIT: "[Unit]\n", **OWN_DNS},
         links=("awgdns0",),
         rules=(*OLD_RULES,
                rule(f"iptables -t filter -C INPUT -s {NET} -d 10.255.53.1 -p udp --dport 53 -j ACCEPT", times=1))),
    # откат копией из /usr/local/sbin при лежащем журнале: файл перехвата снимается руками, скрипт резолвера
    # не зовётся
    Case(S, "rollback.sbin-held", ("--rollback",),
         env=VALUES, seed={UNIT: "[Unit]\n", **OWN_DNS, **HELD},
         links=("awgdns0",),
         rules=(*OLD_RULES,
                rule(f"iptables -t filter -C INPUT -s {NET} -d 10.255.53.1 -p udp --dport 53 -j ACCEPT", times=1)),
         place="sbin"),
    # адрес dummy вшит в конфиги пользователей: dummy и адрес перехвата остаются
    Case(S, "rollback.dummy-referenced", ("--rollback",),
         env=DUMMY, seed={UNIT: "[Unit]\n", **OWN_DNS},
         links=("awgdns0",)),
    # значение не по форме — отказ кодом 3 до любых действий
    Case(S, "bad-subnet", ("--apply",), env={**VALUES, "CLIENT_SUBNET": "10.8.1.0/24;id"}),
    Case(S, "bad-arg", ("--bogus",), env=VALUES),
    # без значений обвязки: режимы, которые пишут правила и таблицы, отказывают кодом 3, прочие идут
    Case(S, "apply.no-values", ("--apply",)),
    Case(S, "install-unit.no-values", ("--install-unit",)),
    Case(S, "dns-table.no-values", ("--dns-table",), seed={UNIT: "[Unit]\n"}),
    Case(S, "rollback.no-values", ("--rollback",), seed={UNIT: "[Unit]\n", **OWN_DNS},
         links=("awgdns0",)),
    Case(S, "plan.no-values", ()),
]
