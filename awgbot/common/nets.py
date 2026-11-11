"""
nets.py — подсети: пересечение с учётом вложенности; проверка IP-литерала.

Одна функция на сервис и тексты: «одинаковые» подсети — частный случай,
192.168.0.0/16 против 192.168.1.0/24 тоже пересечение. Только стандартная
библиотека и без сети: их читают форматы канала (`common/gwchan`). Разрешение
имени в IPv4 с потолком ожидания остаётся в `awgbot/util/nets.py` — его пул и
потолок тесты подменяют на том модуле.
"""
from __future__ import annotations

import ipaddress


def is_ip(host: str) -> bool:
    """IP-литерал (IPv4 или IPv6), а не имя."""
    try:
        ipaddress.ip_address(str(host))
        return True
    except ValueError:
        return False


def is_ipv4(tok: str) -> bool:
    """IPv4-литерал."""
    try:
        return ipaddress.ip_address(str(tok)).version == 4
    except ValueError:
        return False


def normalize(nets) -> list[str]:
    """Подсети строками в каноне («10.9.1.0/24»), без повторов; мусор — мимо."""
    out: list[str] = []
    for n in parse(nets):
        s = str(n)
        if s not in out:
            out.append(s)
    return out


def parse(nets) -> list[ipaddress.IPv4Network]:
    """Подсети объектами; нечитаемые — мимо (strict=False: адрес хоста → сеть)."""
    out = []
    for n in nets or []:
        try:
            out.append(ipaddress.IPv4Network(str(n).strip(), strict=False))
        except ValueError:
            continue
    return out


def overlap(a: list[str], b: list[str]) -> list[str]:
    """Подсети из a, пересекающиеся с какой-либо из b; мусор пропускается."""
    out = []
    for x in a:
        try:
            nx = ipaddress.ip_network(x, strict=False)
        except ValueError:
            continue
        for y in b:
            try:
                if nx.overlaps(ipaddress.ip_network(y, strict=False)):
                    out.append(x)
                    break
            except ValueError:
                continue
    return out
