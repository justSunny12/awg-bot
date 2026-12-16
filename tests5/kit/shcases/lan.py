"""Случаи помощников локальной сети, которые генератор шлюза кладёт в /usr/local/sbin:
свои списки (awg-lan-domain.sh: sync, fill, add) и записи сервисов соседних сетей
(awg-lan-services.sh). Текст помощника — тело heredoc routing-gw-setup.sh."""
from __future__ import annotations

from tests5.kit.shkit import Case, rule

DOM = ("awg-lan-domain.sh", "LAN_DOMAIN:DOMEOF")
SVC = ("awg-lan-services.sh", "LAN_SERVICES:SVCEOF")
D = "/etc/awg-gw/dns/conf.d"
VPN, RU = f"{D}/awg-gw-vpn-user.conf", f"{D}/awg-gw-ru-user.conf"
PEER = f"{D}/awg-gw-peer-services.conf"
GWST = "/etc/awg-gw/gateway.status"
UPC = "/etc/amnezia/amneziawg/awg0.conf"
IN = "<T>/in/list.txt"


def vpn_line(d: str) -> str:
    return f"nftset=/{d}/inet#awg_lan#lan_vpn4\n"


def ru_line(d: str) -> str:
    return f"nftset=/{d}/inet#awg_lan#lan_ru4\n"


def dig(d: str, *ips: str) -> dict:
    return rule(f"dig +short +time=3 +tries=1 @127.0.0.1 {d} A", out="".join(i + "\n" for i in ips))


DIGS = (dig("example.org", "198.51.100.10", "198.51.100.11"), dig("example.com", "198.51.100.20"),
        dig("example.ru", "203.0.113.30"), dig("shop.example.ru", "203.0.113.31"),
        dig("news.example.net"), dig("old.example.net", "198.51.100.40"))
LISTS = {VPN: vpn_line("example.com") + vpn_line("old.example.net"), RU: ru_line("example.ru"),
         GWST: "GW_STATUS=confirmed\nUPLINK_IF=awg0\n",
         UPC: ("[Peer]\nEndpoint = VPN.example.org:51820\n", 0o600),
         "/var/lib/awg-gw/vpn-feed.src": "# feed\nnftset=/shop.example.ru/video.example.net/inet#awg_lan#lan_vpn4\n"}
SNAPSET = rule("nft list set inet awg_lan lan_vpn4",
               out="table inet awg_lan {\n\tset lan_vpn4 {\n\t\ttype ipv4_addr\n\t\tflags interval\n"
                   "\t\telements = { 198.51.100.10 }\n\t}\n}\n")
SYNC_IN = "vpn example.org\nvpn example.com\nru example.ru\nru shop.example.ru\nvpn vpn.example.org\n"


# Файл записей так, как его собирает агент-получатель (две записи SMB подсети 192.168.50.0/24):
# текст снят с эталона случая «put» — его вход и итог совпадают.
SVC_TEXT = (
    "# awg-bot (шлюз): сервисы соседних сетей. Владелец — awg-lan-services.sh.\n"
    "# hash=b1598432b5e5a7a5689166bfc6e4d6628dc9b48a5826fc700be0e0b914bd9233\n"
    "local=/awg.internal/\n"
    "ptr-record=b._dns-sd._udp.0.50.168.192.in-addr.arpa,awg.internal\n"
    "ptr-record=lb._dns-sd._udp.0.50.168.192.in-addr.arpa,awg.internal\n"
    "ptr-record=b._dns-sd._udp.awg.internal,awg.internal\n"
    "ptr-record=lb._dns-sd._udp.awg.internal,awg.internal\n"
    "ptr-record=_services._dns-sd._udp.awg.internal,_smb._tcp.awg.internal\n"
    "ptr-record=_smb._tcp.awg.internal,\"NAS._smb._tcp.awg.internal\"\n"
    "srv-host=\"NAS._smb._tcp.awg.internal\",nas.awg.internal,445\n"
    "txt-record=\"NAS._smb._tcp.awg.internal\",\"\"\n"
    "host-record=nas.awg.internal,192.168.50.10\n"
    "ptr-record=_smb._tcp.awg.internal,\"Backup._smb._tcp.awg.internal\"\n"
    "srv-host=\"Backup._smb._tcp.awg.internal\",nas-2.awg.internal,10445\n"
    "txt-record=\"Backup._smb._tcp.awg.internal\",\"\"\n"
    "host-record=nas-2.awg.internal,192.168.50.10\n"
)


def _svc() -> str:
    return SVC_TEXT


def _dom(name: str, argv: tuple[str, ...], **kw) -> Case:
    return Case(DOM[0], name, argv, helper=DOM[1], unordered=("dig",), **kw)


def _svc_case(name: str, argv: tuple[str, ...], **kw) -> Case:
    # каталог дополнений на хосте с транзитом уже есть (его кладёт обвязка)
    kw["seed"] = {f"{D}/awg-gw-base.conf": "listen-address=127.0.0.1\n", **kw.get("seed", {})}
    return Case(SVC[0], name, argv, helper=SVC[1], **kw)


CASES = [
    # полный список от агента: «напрямую» вычитается из фида, адрес сервера AWG — прочь,
    # набор lan_ru4 — одним nft -f, ушедшие из «в туннель» — из lan_vpn4, слепок набора
    _dom("sync", ("sync", IN), seed={IN: SYNC_IN, **LISTS}, rules=(*DIGS, SNAPSET)),
    _dom("sync.unchanged", ("sync", IN), seed={IN: "vpn example.com\nvpn old.example.net\nru example.ru\n", **LISTS}),
    _dom("sync.bad-line", ("sync", IN), seed={IN: "vpn example.org\nvia example.com\n", **LISTS}),
    _dom("sync.restart-fails", ("sync", IN), seed={IN: SYNC_IN, **LISTS},
         rules=(rule("systemctl restart awg-gw-dns.service", rc=1, times=1), *DIGS)),
    _dom("sync.test-fails", ("sync", IN), seed={IN: SYNC_IN, **LISTS},
         rules=(rule("dnsmasq --test *", rc=1), *DIGS)),
    _dom("sync.lock-busy", ("sync", IN), seed={IN: SYNC_IN, **LISTS}, rules=(rule("flock -w 60 9", rc=1),)),
    # адреса новых доменов «в туннель» без блокировки и рестарта; каталог дополнений уже есть (его кладёт обвязка)
    _dom("fill", ("fill", IN), seed={IN: "example.org\nexample.com\nnot a domain\nnews.example.net\n",
                                     f"{D}/awg-gw-base.conf": "listen-address=127.0.0.1\n"},
         rules=(*DIGS, SNAPSET)),
    _dom("add", ("add", "https://www.Example.org/path", "example.ru", "bad_domain"), seed=LISTS,
         env={"AWG_HTML": "1"}, rules=(*DIGS, SNAPSET)),
    _dom("del", ("del", "example.com", "absent.example.net"), seed=LISTS, rules=(*DIGS, SNAPSET)),
    _dom("list", ("list",), seed=LISTS),
    _svc_case("put", ("<T>/in/peer.conf",), seed={"<T>/in/peer.conf": _svc()}),
    _svc_case("put.same", ("<T>/in/peer.conf",), seed={"<T>/in/peer.conf": _svc(), PEER: _svc()}),
    _svc_case("put.bad-line", ("<T>/in/peer.conf",), seed={"<T>/in/peer.conf": _svc() + "address=/x/192.0.2.4\n"}),
    _svc_case("put.test-fails", ("<T>/in/peer.conf",), seed={"<T>/in/peer.conf": _svc(), PEER: "local=/awg.internal/\n"},
              rules=(rule("dnsmasq --test *", rc=1),)),
    _svc_case("put.restart-fails", ("<T>/in/peer.conf",), seed={"<T>/in/peer.conf": _svc(), PEER: "local=/awg.internal/\n"},
              rules=(rule("systemctl restart awg-gw-dns.service", rc=1, times=1),)),
    _svc_case("remove", (), seed={PEER: _svc()}),
    _svc_case("remove.restart-fails", (), seed={PEER: _svc()},
              rules=(rule("systemctl restart awg-gw-dns.service", rc=1, times=1),)),
    _svc_case("remove.nothing", ()),
]
