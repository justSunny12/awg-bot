"""Случаи install/routing-host-setup.sh: обвязка сервера AWG под VPN-транзит."""
from __future__ import annotations

from tests5.kit.shcases._common import APP_YAML
from tests5.kit.shkit import Case, rule

S = "routing-host-setup.sh"
APP = "/etc/awg-bot/conf/app.yaml"
RESOLVER = "/etc/dnsmasq.d/awgbot-resolver.conf"
UNIT = "/etc/systemd/system/awg-bot-routing.service"
NET = "10.8.1.0/24"

UNITS = rule("systemctl list-unit-files", out="dnsmasq.service enabled enabled\nnftables.service enabled enabled\n")
# остатки прежних выпусков: перехват :53 правилами iptables и маскарад подсети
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
APP_FACADE = APP_YAML.replace('dns1: "1.1.1.1"', 'dns1: "10.66.66.1"')
APP_DUMMY = APP_YAML.replace('dns1: "1.1.1.1"', 'dns1: "10.255.53.1"')

CASES = [
    # прежняя схема: резолвера бота нет — dummy-интерфейс, полный конфиг dnsmasq; остатки
    # прежних правил снимаются, чужой маршрут до подсети — прочь, ip_forward и rp_filter
    Case(S, "apply.dummy", ("--apply",), seed={APP: APP_YAML, **SYSCTL},
         rules=(UNITS, STALE_ROUTE, *OLD_RULES)),
    # резолвер бота слушает .1: перехват на него, dummy не нужен, конфиг — без адресов
    Case(S, "apply.resolver", ("--apply",),
         seed={APP: APP_YAML, RESOLVER: "listen-address=10.8.1.1\nbind-interfaces\n",
               "/proc/sys/net/ipv4/ip_forward": "1\n"},
         links=("awgdns0",),
         rules=(UNITS,
                rule("nft -j list table inet awg_bot_guard", out='{"nftables": [{"rule": {"expr": [{"masquerade": null}]}}]}\n'),
                rule(f"iptables -t filter -C INPUT -s {NET} -d 10.8.1.1 -p udp --dport 53 -j ACCEPT"),
                rule(f"ip route show {NET}", out=f"{NET} dev awg0 proto kernel scope link\n"))),
    # фасадный адрес из конфигов устройств (dns1 = 10.*): второй адрес на dummy, его INPUT
    Case(S, "apply.facade", ("--apply",), seed={APP: APP_FACADE},
         links=("awgdns0",),
         rules=(UNITS,
                rule("ip addr show awgdns0", out="3: awgdns0: <BROADCAST,NOARP,UP>\n    inet 10.255.53.1/32 scope global awgdns0\n"))),
    # юнита dnsmasq нет (только dnsmasq-base): конфиг записан, дальше — отказ кодом 1
    Case(S, "apply.no-dnsmasq-unit", ("--apply",), seed={APP: APP_YAML},
         rules=(rule("systemctl list-unit-files", out="ssh.service enabled enabled\n"),)),
    Case(S, "apply.nft-refuses", ("--apply",), seed={APP: APP_YAML},
         rules=(UNITS, rule("nft -f -", rc=1, err="Error: syntax error\n"))),
    Case(S, "plan", (), seed={APP: APP_YAML}, rules=(UNITS, STALE_ROUTE, *OLD_RULES)),
    Case(S, "install-unit", ("--install-unit",), seed={APP: APP_YAML}),
    Case(S, "dns-table.with-unit", ("--dns-table",), env={"AWG_ROUTING_LOCK_WAIT": "30"},
         seed={APP: APP_YAML, UNIT: "[Unit]\n"}, rules=OLD_RULES),
    Case(S, "dns-table.no-unit", ("--dns-table",), seed={APP: APP_YAML}),
    Case(S, "dns-table.lock-busy", ("--dns-table",), env={"AWG_ROUTING_LOCK_WAIT": "x"},
         seed={APP: APP_YAML, UNIT: "[Unit]\n"}, rules=(rule("flock -w 120 9", rc=1),)),
    Case(S, "dns-table.nft-refuses", ("--dns-table",), seed={APP: APP_YAML, UNIT: "[Unit]\n"},
         rules=(rule("nft -f -", rc=1),)),
    Case(S, "rollback", ("--rollback",),
         seed={APP: APP_YAML, UNIT: "[Unit]\n", "/etc/dnsmasq.d/awgbot-base.conf": "bind-interfaces\n",
               "/etc/systemd/system/dnsmasq.service.d/ipset.conf": "[Service]\n"},
         links=("awgdns0",),
         rules=(*OLD_RULES,
                rule(f"iptables -t filter -C INPUT -s {NET} -d 10.255.53.1 -p udp --dport 53 -j ACCEPT", times=1),
                rule(f"iptables -t filter -C FORWARD -s {NET} -m comment --comment awg-bot -j ACCEPT", times=1),
                rule(f"iptables -t filter -C FORWARD -d {NET} -m comment --comment awg-bot -j ACCEPT", times=1))),
    # адрес dummy вшит в конфиги пользователей: dummy и конфиг dnsmasq остаются
    Case(S, "rollback.dummy-referenced", ("--rollback",),
         seed={APP: APP_DUMMY, UNIT: "[Unit]\n", "/etc/dnsmasq.d/awgbot-base.conf": "bind-interfaces\n"},
         links=("awgdns0",)),
    # значение не по форме — отказ кодом 2 до любых действий
    Case(S, "bad-subnet", ("--apply",), env={"CLIENT_SUBNET": "10.8.1.0/24;id"}),
    Case(S, "bad-arg", ("--bogus",), seed={APP: APP_YAML}),
]
