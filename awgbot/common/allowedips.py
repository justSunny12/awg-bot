"""allowedips.py — пределы правила `AllowedIPs` конфига линка сервер ↔ шлюз: сколько записей, наименьший префикс,
в каких диапазонах.

Одно место для обеих сторон агента: сервер не собирает конфиг линка, который шлюз отверг бы (сборка документа слота),
шлюз проверяет присланный документ до первого действия. Те же числа — строки `allowed_max`, `allowed_min_prefix`,
`allowed_nets` файла поставки `install/gw-wg-allow.list`, по которым конфиг проверяет второй рубеж — скрипт обвязки
шлюза при постановке; правка файла без правки здесь (и наоборот) развела бы правило агента и скрипта, поэтому
равенство сверяет тест-сторож. Остальное правило (обязательные записи, «только из документа», пересечения с
локальными подсетями) — у сторон: оно зависит от документа.
"""
from __future__ import annotations

import ipaddress
from typing import Final

ALLOWED_MAX: Final = 16                          # записей `AllowedIPs` у линка — не больше
ALLOWED_MIN_PREFIX: Final = 16                   # префикс каждой записи — не короче
ALLOWED_NETS: Final = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")    # записи — только внутри (RFC 1918)
_NETS: Final = tuple(ipaddress.IPv4Network(n) for n in ALLOWED_NETS)


def entry_fits(net: ipaddress.IPv4Network) -> bool:
    """Запись по пределам: префикс не короче `ALLOWED_MIN_PREFIX` и целиком внутри одного из `ALLOWED_NETS`."""
    return net.prefixlen >= ALLOWED_MIN_PREFIX and any(net.subnet_of(p) for p in _NETS)


__all__ = ["ALLOWED_MAX", "ALLOWED_MIN_PREFIX", "ALLOWED_NETS", "entry_fits"]
