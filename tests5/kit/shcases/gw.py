"""Случаи install/routing-gw-setup.sh: обвязка шлюза — линк, аплинк, сопряжение, полный прогон."""
from __future__ import annotations

import base64

from tests5.kit.shcases._common import OBF, key
from tests5.kit.shkit import Case, rule

S = "routing-gw-setup.sh"
HC = "/etc/amnezia/amneziawg"
LINK = f"{HC}/awglink.conf"
UP = f"{HC}/awg0.conf"
GWE = "/etc/awg-gw"
IN = "<T>/in/link.conf"
UIN = "<T>/in/uplink.conf"
DEV_PUB = key("devpub")


def link_conf(tag: str = "a", allowed: str = "10.8.1.0/24, 10.99.99.0/30", keepalive: str = "25-35") -> str:
    return (f"[Interface]\nAddress = 10.99.99.2/30\nPrivateKey = {key('lk' + tag)}\n{OBF}\n[Peer]\n"
            f"PublicKey = {key('lkpub' + tag)}\nPresharedKey = {key('lkpsk' + tag)}\nEndpoint = 203.0.113.10:443\n"
            f"AllowedIPs = {allowed}\nPersistentKeepalive = {keepalive}\n")


def uplink_conf(tag: str = "a", table: bool = True) -> str:
    return (f"[Interface]\nPrivateKey = {key('up' + tag)}\nAddress = 10.8.0.7/32\n" + ("Table = off\n" if table else "")
            + f"{OBF}\n[Peer]\nPublicKey = {key('uppub' + tag)}\nEndpoint = 198.51.100.40:51820\n"
            "AllowedIPs = 0.0.0.0/0\nPersistentKeepalive = 25\n")


# хост шлюза: маршрут по умолчанию через роутер локальной сети, адрес линка /30
HOST = (
    rule("ip route show default", out="default via 192.168.1.1 dev eth0 proto dhcp src 192.168.1.10 metric 100\n"),
    rule("ip -4 -o addr show dev awglink",
         out="5: awglink    inet 10.99.99.2/30 scope global awglink\\       valid_lft forever preferred_lft forever\n"),
    rule("ip -4 route show dev eth0 scope link", out="192.168.1.0/24 proto kernel src 192.168.1.10\n"),
    rule("ip -4 route show scope link",
         out="192.168.1.0/24 dev eth0 proto kernel scope link src 192.168.1.10\n"
             "10.99.99.0/30 dev awglink proto kernel scope link src 10.99.99.2\n"),
    rule("ip -4 -o addr show", out="1: lo    inet 127.0.0.1/8 scope host lo\n"
                                   "2: eth0    inet 192.168.1.10/24 brd 192.168.1.255 scope global eth0\n"),
    rule("awg show awg0 public-key", out=DEV_PUB + "\n"),
    rule("awg pubkey", out=DEV_PUB + "\n", stdin=True),
)
UNIT_ENV = {"CLIENT_SUBNET": "10.8.1.0/24", "LINK_IF": "awglink", "ADMIN_IPS": "10.8.1.2 10.8.1.3",
            "GATEWAY_PUBKEY": DEV_PUB, "LINK_CHANNEL_PORT": "8787"}
JOIN_NFT = "table inet awg_gw_join\ndelete table inet awg_gw_join\ntable inet awg_gw_join {\n}\n"
FW_ENV = "ADMIN_IPS_EXTRA=\"192.168.1.20\"\nSSH_PORT=2222\nSSH_FILTER=1\nSSH_ALLOW='203.0.113.0/24 junk;x'\n"
LIVE = {LINK: (link_conf(), 0o600), UP: (uplink_conf(), 0o600)}
# свой экземпляр резолвера после рестарта держит оба наших адреса; системный резолвер — на 127.0.0.53
DNS_PID = rule("systemctl show -p MainPID --value awg-gw-dns.service", out="4242\n")
DNS_BOUND = rule("ss -Hlnup *", out='UNCONN 0 0 127.0.0.1:53 0.0.0.0:* users:(("dnsmasq",pid=4242,fd=4))\n'
                                   'UNCONN 0 0 192.168.1.10:53 0.0.0.0:* users:(("dnsmasq",pid=4242,fd=6))\n'
                                   'UNCONN 0 0 127.0.0.53%lo:53 0.0.0.0:* users:(("systemd-resolve",pid=300,fd=13))\n')
DROP = rule("iptables -w -S FORWARD",
            out="-P FORWARD DROP\n-A FORWARD -i awgold -m comment --comment awg-bot -j ACCEPT\n")

CASES = [
    # только AllowedIPs: syncconf без перезапуска, маршруты в линк — новые поставить, ушедшие снять
    Case(S, "link-apply.syncconf", ("--link-apply", IN),
         env={**UNIT_ENV, "PEER_LAN_NETS": "192.168.50.0/24", "IFACE_NETS": "192.168.1.0/24"},
         seed={IN: link_conf(allowed="10.8.1.0/24, 10.99.99.0/30, 192.168.50.0/24"),
               LINK: (link_conf(keepalive="25"), 0o600)},
         links=("awglink",), rules=HOST),
    # другие ключи: down, прежняя таблица защиты до подъёма, up
    Case(S, "link-apply.restart", ("--link-apply", IN), env=UNIT_ENV,
         seed={IN: link_conf("b"), LINK: (link_conf(), 0o600), f"{GWE}/guard.nft": "table inet awg_gw_guard {\n}\n"},
         links=("awglink",), rules=HOST),
    Case(S, "link-apply.unchanged", ("--link-apply", IN), env=UNIT_ENV,
         seed={IN: link_conf(), LINK: (link_conf(), 0o600)}, links=("awglink",), rules=HOST),
    Case(S, "link-apply.refused", ("--link-apply", IN), env=UNIT_ENV,
         seed={IN: link_conf(allowed="0.0.0.0/0")}, rules=HOST),
    Case(S, "link-apply.up-fails", ("--link-apply", IN), env=UNIT_ENV,
         seed={IN: link_conf("b"), LINK: (link_conf(), 0o600)}, links=("awglink",),
         rules=(rule("awg-quick up awglink", rc=1, times=1), *HOST)),
    Case(S, "link-apply.syncconf-fails", ("--link-apply", IN), env=UNIT_ENV,
         seed={IN: link_conf(keepalive="20"), LINK: (link_conf(), 0o600)}, links=("awglink",),
         rules=(rule("awg syncconf *", rc=1), *HOST)),
    # возврат на конфиг по токену (только /30) — проверка вида join
    Case(S, "link-apply.join-kind", ("--link-apply", IN), env={**UNIT_ENV, "LINK_CHECK_KIND": "join"},
         seed={IN: link_conf("j", allowed="10.99.99.0/30")}, rules=HOST),
    Case(S, "uplink", ("--uplink", UIN), env={**UNIT_ENV, "UPLINK_IF": "awg0", "AWG_GW_LOCK_HELD": "1"},
         seed={UIN: uplink_conf("b"), UP: (uplink_conf(), 0o600)}, links=("awg0",), rules=HOST),
    Case(S, "uplink.unchanged", ("--uplink", UIN), env={**UNIT_ENV, "UPLINK_IF": "awg0"},
         seed={UIN: uplink_conf("b")}, links=("awg0",), rules=HOST, pre=(("--uplink", UIN), ("--uplink-commit",))),
    # новый аплинк не поднялся — прежний конфиг назад, подъём на нём
    Case(S, "uplink.start-fails", ("--uplink", UIN), env={**UNIT_ENV, "UPLINK_IF": "awg0"},
         seed={UIN: uplink_conf("b"), UP: (uplink_conf(), 0o600)}, links=("awg0",),
         rules=(rule("systemctl start awg-quick@awg0", rc=1, times=1), *HOST)),
    Case(S, "uplink.no-table-off", ("--uplink", UIN), env={**UNIT_ENV, "UPLINK_IF": "awg0"},
         seed={UIN: uplink_conf("b", table=False)}, rules=HOST),
    Case(S, "uplink.no-name", ("--uplink", UIN), env=UNIT_ENV, seed={UIN: uplink_conf("b")}, rules=HOST),
    Case(S, "uplink-commit", ("--uplink-commit",), env={"UPLINK_IF": "awg0"},
         seed={**LIVE, f"{UP}.before": (uplink_conf("old"), 0o600)}),
    Case(S, "uplink-revert", ("--uplink-revert",), env={"UPLINK_IF": "awg0"},
         seed={**LIVE, f"{UP}.before": (uplink_conf("old"), 0o600)}, links=("awg0",)),
    Case(S, "uplink-revert.nothing", ("--uplink-revert",), env={"UPLINK_IF": "awg0"}, seed=LIVE),
    Case(S, "uplink-revert.start-fails", ("--uplink-revert",), env={"UPLINK_IF": "awg0"},
         seed={**LIVE, f"{UP}.before": (uplink_conf("old"), 0o600)}, rules=(rule("systemctl start awg-quick@awg0", rc=1),)),
    # подключение командой: карантинная таблица, копия себя, линк на ключах токена
    Case(S, "join", ("--join", IN), env={"LINK_IF": "awglink"},
         seed={IN: link_conf("j", allowed="10.99.99.0/30")}, rules=HOST),
    Case(S, "join.up-fails", ("--join", IN), env={"LINK_IF": "awglink"},
         seed={IN: link_conf("j", allowed="10.99.99.0/30")}, links=("awglink",),
         rules=(rule("awg-quick up awglink", rc=1), *HOST)),
    Case(S, "join.nft-refuses", ("--join", IN), seed={IN: link_conf("j", allowed="10.99.99.0/30")},
         rules=(rule("nft -c -f *", rc=1), *HOST)),
    # полный прогон в конце сопряжения: помеченный шлюз, карантин снимается
    Case(S, "apply.join-finish", ("--apply", IN), env={**UNIT_ENV, "JOIN_FINISH": "1"},
         seed={IN: link_conf(), UP: (uplink_conf(), 0o600), f"{GWE}/join.nft": JOIN_NFT, f"{GWE}/firewall.env": FW_ENV,
               "/proc/sys/net/ipv4/ip_forward": "1\n"},
         links=("awg0", "eth0"), rules=(DROP, *HOST)),
    # карантин остаётся до конца сопряжения; юнит тот же — без daemon-reload
    Case(S, "apply.quarantine-stays", ("--apply", IN), env=UNIT_ENV,
         seed={IN: link_conf(), UP: (uplink_conf(), 0o600), f"{GWE}/join.nft": JOIN_NFT},
         links=("awg0", "awglink", "eth0"), rules=HOST, pre=(("--apply", IN),)),
    Case(S, "apply.unmarked", ("--apply", IN), env={"ADMIN_IPS": ""}, seed={IN: link_conf()},
         links=("eth0",), rules=HOST),
    # устройство ещё на прежнем ключе пометки (смена ключа устройства)
    Case(S, "apply.prev-key", ("--apply", IN),
         env={**UNIT_ENV, "GATEWAY_PUBKEY": key("newdev"), "GATEWAY_PREV_PUBKEY": DEV_PUB},
         seed={IN: link_conf(), UP: (uplink_conf(), 0o600)}, links=("awg0", "awglink", "eth0"), rules=HOST),
    Case(S, "apply.foreign", ("--apply", IN), env={**UNIT_ENV, "GATEWAY_PUBKEY": key("otherdev")},
         seed={IN: link_conf(), UP: (uplink_conf(), 0o600)}, links=("awg0", "awglink", "eth0"), rules=HOST),
    Case(S, "apply.unconfirmed", ("--apply", IN), env=UNIT_ENV, seed={IN: link_conf()}, links=("eth0",), rules=HOST),
    # чистое устройство: аплинк из документа (UPLINK_B64), оверрайд awg-quick@
    Case(S, "apply.uplink-b64", ("--apply", IN),
         env={**UNIT_ENV, "UPLINK_B64": base64.b64encode(uplink_conf("c").encode()).decode()},
         seed={IN: link_conf()}, links=("eth0",), rules=HOST),
    # VPN-транзит: свой экземпляр резолвера локальной сети, таблица awg_lan, помощники, слепки наборов
    Case(S, "apply.lan", ("--apply", IN),
         env={**UNIT_ENV, "LAN_MODE": "1", "LAN_SUBNETS": "192.168.1.0/24", "RESOLVER": "10.8.1.1",
              "PEER_LAN_NETS": "192.168.50.0/24"},
         seed={IN: link_conf(allowed="10.8.1.0/24, 10.99.99.0/30, 192.168.50.0/24, 10.8.1.1/32"),
               UP: (uplink_conf(), 0o600),
               "/var/lib/awg-gw/lan_vpn4.nft": "table inet awg_lan {\n  set lan_vpn4 {\n    type ipv4_addr\n"
                                               "    flags interval\n    elements = { 198.51.100.0/24 }\n  }\n}\n",
               "/var/lib/awg-gw/lan_vpn_nets4.nft": "add rule inet awg_lan prerouting drop\n",
               "/var/lib/awg-gw/restore/awg-gw-vpn-user.conf": "nftset=/example.org/inet#awg_lan#lan_vpn4\n",
               # программа пришла зависимостью: пакет-владелец помечен «авто»
               "/var/lib/apt/extended_states": "Package: dnsmasq-base\nArchitecture: amd64\nAuto-Installed: 1\n"},
         links=("awg0", "eth0"),
         rules=(rule("systemctl is-active --quiet awg-gw-dns.service", rc=3, times=1),
                rule("dpkg-query -S *", out="dnsmasq-base: /usr/sbin/dnsmasq\n"),
                rule("dnsmasq --help", out="  -A, --filter-AAAA   Filter all AAAA requests.\n"),
                DNS_PID, DNS_BOUND, *HOST)),
    # :53 на всех адресах держит чужой процесс — честный отказ транзита до apt, остальная обвязка стоит
    Case(S, "apply.lan-port53-busy", ("--apply", IN),
         env={**UNIT_ENV, "LAN_MODE": "1", "LAN_SUBNETS": "192.168.1.0/24"},
         seed={IN: link_conf(), UP: (uplink_conf(), 0o600)}, links=("awg0", "eth0"),
         rules=(rule("ss -Hlnup *", out='UNCONN 0 0 0.0.0.0:53 0.0.0.0:* users:(("resolved",pid=9,fd=7))\n'), *HOST)),
    # программы dnsmasq и dig нет — apt ставит dnsmasq-base и dnsutils; avahi жив без avahi-utils — ставится
    Case(S, "apply.lan-apt", ("--apply", IN),
         env={**UNIT_ENV, "LAN_MODE": "1", "LAN_SUBNETS": "192.168.1.0/24"},
         seed={IN: link_conf(), UP: (uplink_conf(), 0o600)}, links=("awg0", "eth0"),
         absent=("dnsmasq", "dig", "avahi-browse"),
         rules=(DNS_PID, DNS_BOUND, *HOST)),
    # юнит переписан, пока прогон юнита ждал замка: перезапуск себя со строками юнита
    Case(S, "apply.unit-stale", ("--apply", IN), env={**UNIT_ENV, "AWG_GW_UNIT_RUN": "1"},
         seed={IN: link_conf(), UP: (uplink_conf(), 0o600),
               "/etc/systemd/system/awg-link-gw.service": "[Service]\nEnvironment=CLIENT_SUBNET=10.8.2.0/24\n"
                                                          "Environment=LINK_IF=awglink\n"
                                                          'Environment="ADMIN_IPS=10.8.2.2"\n'},
         links=("awg0", "awglink", "eth0"), rules=HOST),
    # транзит выключен — свой юнит и свои файлы снимаются, личные списки уходят в restore,
    # чужой файл системного dnsmasq и его каталог не тронуты, прежний файл sysctl с ключом интерфейса снят
    Case(S, "apply.lan-off", ("--apply", IN), env=UNIT_ENV,
         seed={IN: link_conf(), UP: (uplink_conf(), 0o600), f"{GWE}/lan.nft": "table inet awg_lan {\n}\n",
               f"{GWE}/dns/dnsmasq.conf": "bind-interfaces\n",
               f"{GWE}/dns/conf.d/awg-gw-base.conf": "listen-address=127.0.0.1,192.168.1.10\n",
               f"{GWE}/dns/conf.d/awg-gw-ru-user.conf": "nftset=/example.ru/inet#awg_lan#lan_ru4\n",
               "/etc/systemd/system/awg-gw-dns.service": "[Service]\n",
               "/etc/sysctl.d/98-awg-gw-lan.conf": "net.ipv4.conf.eth0.rp_filter = 2\n",
               "/etc/dnsmasq.d/omv.conf": "interface=eth0\n",
               "/usr/local/sbin/awg-lan-lists.sh": ("#!/bin/sh\n", 0o755)},
         links=("awg0", "awglink", "eth0"),
         rules=(rule("nft list table inet awg_lan"), *HOST)),
    Case(S, "apply.lock-busy", ("--apply", IN), env=UNIT_ENV, seed={IN: link_conf()},
         rules=(rule("flock -w 300 7", rc=1), *HOST)),
    Case(S, "rollback", ("--rollback",),
         seed={**LIVE, f"{GWE}/join.nft": JOIN_NFT, f"{GWE}/firewall.env": FW_ENV, f"{GWE}/guard.nft": "table\n",
               f"{GWE}/gateway.status": "GW_STATUS=confirmed\nUPLINK_IF=awg0\n",
               "/etc/systemd/system/awg-link-gw.service": "[Service]\n",
               "/etc/systemd/system/awg-quick@awg0.service.d/awg-gw.conf": "[Unit]\n"},
         links=("awglink", "awg0"),
         rules=(rule("iptables -w -S FORWARD", out="-P FORWARD ACCEPT\n-A FORWARD -i awglink -m comment --comment "
                                                   "awg-bot -j ACCEPT\n-A FORWARD -o eth9 -j ACCEPT\n"),
                rule("iptables -w -C FORWARD -o awg0 -j ACCEPT", times=1),
                rule("iptables -t nat -C POSTROUTING -s 10.8.1.0/24 -o eth0 -j MASQUERADE", times=1), *HOST)),
    Case(S, "plan", (), env={**UNIT_ENV, "LAN_MODE": "1", "PEER_LAN_NETS": "192.168.50.0/24",
                             "LAN_SUBNETS": "192.168.1.0/24"}, rules=HOST),
    Case(S, "bad-wan", ("--apply", IN), env={"WAN_IF": "eth0;x"}),
]
