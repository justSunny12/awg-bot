"""
nets.py — подсети: пересечение с учётом вложенности; проверка IP-литерала;
род записи списка входа; наборы без пересечений.

Одна функция на сервис и тексты: «одинаковые» подсети — частный случай,
192.168.0.0/16 против 192.168.1.0/24 тоже пересечение. Только стандартная
библиотека и без сети: их читают форматы канала (`common/gwchan`), сборка
таблицы файервола у агента и её текст у службы хоста. Разрешение имени в IPv4
с потолком ожидания остаётся в `awgbot/util/nets.py` — его пул и потолок тесты
подменяют на том модуле.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any, Sequence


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


def classify(entry: object) -> tuple[str, str]:
    """Запись списка входа → ('4'|'6'|'host', нормализованное значение).
    Некорректная — `ValueError`."""
    e = str(entry).strip()
    if not e:
        raise ValueError("пустая запись")
    if "%" in e:
        # зона IPv6 (fe80::1%eth0): в ней допустимы любые знаки, и запись ушла бы в текст таблицы как есть
        raise ValueError("адрес с зоной (%) не принимается")
    try:
        net = ipaddress.ip_network(e, strict=False)
        return ("4" if net.version == 4 else "6"), str(net)
    except ValueError:
        pass
    if re.fullmatch(r"[A-Za-z0-9.-]{1,253}", e) and "." in e and not e[0].isdigit():
        return "host", e.lower()
    raise ValueError(f"не IP, не CIDR и не имя хоста: {e!r}")


def noverlap(elems: Sequence[str]) -> list[str]:
    """Элементы набора `flags interval` без пересечений: nft отвергает всю
    таблицу на «conflicting intervals» (подсеть и адрес в ней, имя DynDNS в
    подсеть списка, анонс Telegram шире выученной сети) — таблица застывала
    прежней, а сверка падала каждый такт. Пересечения схлопываются; без них —
    как есть, порядок не трогаем (текст таблицы = её состояние)."""
    items = list(elems)
    nets: list[Any]
    try:
        nets = [ipaddress.ip_network(str(e), strict=False) for e in items]
    except ValueError:
        return items                                   # не адреса — не наш случай
    overlap = False
    for fam in (4, 6):
        end = None
        for n in sorted((n for n in nets if n.version == fam), key=lambda n: (n.network_address, -n.prefixlen)):
            if end is not None and n.network_address <= end:
                overlap = True
                break
            end = n.broadcast_address
        if overlap:
            break
    if not overlap:
        return items
    out: list[str] = []
    for fam in (4, 6):
        out += [str(n) for n in ipaddress.collapse_addresses(n for n in nets if n.version == fam)]
    return out
