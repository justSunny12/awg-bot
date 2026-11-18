"""link.py — общие правила обоих концов канала конфигурации, не слова: порт по умолчанию, адреса сторон в /30
линка, ключи обвязки, которые шлюз называет в снимке, отпечаток фидов, чистка отпечатков из чужого слова.

Порт канала — настройка сервера (`slots`, `app.routing.link_channel_port`); здесь только его умолчание,
одно на два конца. Слова для человека (имена ключей обвязки) — `render/gateway`.
"""
from __future__ import annotations

import hashlib
import ipaddress
from typing import Final

DEFAULT_PORT: Final = 8787
BUNDLE_KEYS: Final = ("ADMIN_IPS", "LAN_SUBNETS", "LAN_MODE", "RESOLVER", "PEER_LAN_NETS")   # ключи обвязки в снимке


def snap_field(key: str) -> str:
    """Имя поля блока `bundle` снимка по ключу обвязки: «ADMIN_IPS» → «admin_ips»."""
    return key.lower()


def link_hosts(cidr: str) -> tuple[str, str]:
    """(адрес сервера, адрес шлюза) в /30 линка — первый и второй хост, ровно так их раздаёт скрипт линка.
    Подсеть не /30 или битая — («», «»)."""
    try:
        net = ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        return "", ""
    if net.version != 4 or net.prefixlen != 30:
        return "", ""
    hosts = list(net.hosts())
    return str(hosts[0]), str(hosts[1])


def feeds_hash(domains: str, nets: str) -> str:
    """Отпечаток фидов локальной сети: sha256 от «домены \\n--\\n подсети», hex. Одно правило на сервере и
    на шлюзе: разойдись оно, шлюз отвергал бы каждую доставку и качал бы фиды сам."""
    return hashlib.sha256((domains + "\n--\n" + nets).encode()).hexdigest()


def clean_hex(value: object, limit: int = 64) -> str:
    """Отпечаток из чужого слова — только знаки hex строчными (заглавные и прочее выброшены), не длиннее `limit`;
    не строка — её запись строкой (число 5 → «5»), `None` — пусто."""
    return "".join(c for c in str(value or "") if c in "0123456789abcdef")[:limit]
