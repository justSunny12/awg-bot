"""subnet.py — подсеть пользователей интерфейса по его строкам `Address`.

Адреса блока `169.254.88.0/24` подсетью пользователей не считаются: на интерфейсе сервера, перенесённом из
прежней установки, мог остаться адрес ответчика зондов кворума, и первая строка `Address` тогда — не подсеть
пользователей.
"""
from __future__ import annotations

import ipaddress
from typing import Final, Sequence

from awgbot.proto.types import IfAddr4, Net4

PROBE_NET: Final = ipaddress.IPv4Network("169.254.88.0/24")


def user_subnet(iface_addrs: Sequence[IfAddr4]) -> Net4 | None:
    """Подсеть пользователей интерфейса: первый адрес вне блока зондов; нет такого — `None`."""
    net = _first_user_net([str(a) for a in iface_addrs])
    return Net4(net) if net is not None else None


def probes_apart(iface_addrs: Sequence[IfAddr4]) -> bool:
    """Правило зондов действует на интерфейсе: ни одна подсеть пользователей (адреса вне блока; все в блоке — они
    сами) блок не пересекает. Пересекает — адрес блока может быть адресом пользователя, и пир с одними адресами
    блока сверяется как любой чужой: пропустить его значило бы оставить чужой доступ без тревоги."""
    addrs = [_value(str(a)) for a in iface_addrs]
    for a in [a for a in addrs if not _is_probe(a)] or addrs:
        try:
            net = ipaddress.ip_interface(a).network
        except ValueError:
            continue
        if isinstance(net, ipaddress.IPv4Network) and net.overlaps(PROBE_NET):
            return False
    return True


def probe_route(value: str) -> bool:
    """Значение `AllowedIPs` — маршрут IPv4 внутри блока зондов; IPv6 и мусор — нет."""
    try:
        net = ipaddress.ip_network(_value(value), strict=False)
    except ValueError:
        return False
    return isinstance(net, ipaddress.IPv4Network) and net.subnet_of(PROBE_NET)


def _first_user_net(addrs: Sequence[str]) -> str | None:
    """Сеть первого адреса вне блока строкой CIDR; такого нет или не разобрать — `None`."""
    for a in addrs:
        if _is_probe(a):
            continue
        try:
            return str(ipaddress.IPv4Interface(_value(a)).network)
        except ValueError:
            continue
    return None


def _is_probe(ip: str) -> bool:
    """Адрес (с длиной префикса или без) — в блоке; мусор и IPv6 — нет."""
    try:
        addr = ipaddress.ip_interface(_value(ip)).ip
    except ValueError:
        return False
    return addr.version == 4 and addr in PROBE_NET


def _value(v: str) -> str:
    """Значение конфига без комментария в конце строки и пробелов."""
    return str(v or "").split("#", 1)[0].strip()


__all__ = ["PROBE_NET", "probe_route", "probes_apart", "user_subnet"]
