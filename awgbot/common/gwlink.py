"""
gwlink.py — общие правила обеих сторон канала ВПС ↔ шлюз, которые раньше жили
копиями и расходились: порт по умолчанию (DEFAULT_PORT), адреса сторон в /30
линка (link_hosts), отпечаток фидов (feeds_hash), таблица ключей бандла и их
человеческих имён (BUNDLE_KEYS, KEY_HUMAN, snap_field — поле снимка), чистка
отпечатка из чужого сообщения (clean_hex), отказ разбора сообщения
(ProtocolError — его бросают и конверт, и словари каналов пары и гостевого
канала в `common/pairproto`).

Только стандартная библиотека: их читают форматы канала (`common/gwchan`) и обе
стороны. Конверт канала (подпись, нонсы, добивка, keepalive) и порт из
настроек сервера остаются в `awgbot/util/gwlink.py`: ключ конверта выводится
сторонней криптобиблиотекой, а настройки в common не читают.
"""
from __future__ import annotations

import hashlib

# ── общие правила обеих сторон ───────────────────────────────────────────────
# Одно место на то, что раньше жило в трёх-шести копиях и расходилось: порт по
# умолчанию, адреса сторон в /30, отпечаток фидов, таблица ключей конфигурации.

DEFAULT_PORT = 8787

# Ключи юнита обвязки, которые документ конфигурации (раздел env, domain/gwcfg)
# пишет строками Environment= и которые сверяет снимок; имена — те же, что в
# документе, поле снимка — ключ в нижнем регистре (`bundle.<ключ>`).
BUNDLE_KEYS = ("ADMIN_IPS", "LAN_SUBNETS", "LAN_MODE", "RESOLVER", "PEER_LAN_NETS")
KEY_HUMAN = {"ADMIN_IPS": "устройства администратора", "LAN_SUBNETS": "локальные подсети",
             "LAN_MODE": "VPN-транзит", "RESOLVER": "резолвер",
             "PEER_LAN_NETS": "локальные подсети других шлюзов"}


def snap_field(key: str) -> str:
    return key.lower()


def link_hosts(cidr: str) -> tuple[str, str]:
    """(адрес ВПС, адрес шлюза) в /30 линка: первый и второй хост — ровно так их
    раздаёт скрипт линка. Пусто — подсеть не /30 или битая."""
    import ipaddress
    try:
        net = ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        return "", ""
    if net.version != 4 or net.prefixlen != 30:
        return "", ""
    hosts = list(net.hosts())
    return str(hosts[0]), str(hosts[1])


def feeds_hash(domains: str, nets: str) -> str:
    """Отпечаток фидов локальной сети — одно правило на ВПС и на шлюзе:
    разойдись оно, шлюз отвергал бы каждую доставку и качал бы фиды сам."""
    return hashlib.sha256((domains + "\n--\n" + nets).encode()).hexdigest()


class ProtocolError(ValueError):
    """Сообщение не разобрано: подпись (в том числе чужой сессии), порядок, размер."""


def clean_hex(value, limit: int = 64) -> str:
    """Отпечаток из чужого сообщения — только hex и не длиннее limit: всё
    остальное (в том числе HTML) в state и на экраны не попадает."""
    return "".join(c for c in str(value or "") if c in "0123456789abcdef")[:limit]
