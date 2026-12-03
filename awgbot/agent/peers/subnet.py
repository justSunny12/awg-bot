"""subnet.py — подсети пользователей интерфейса по его строкам `Address` и правило зондов кворума.

Адреса блока `169.254.88.0/24` подсетью пользователей не считаются: на интерфейсе сервера, перенесённом из
прежней установки, мог остаться адрес ответчика зондов кворума, и первая строка `Address` тогда — не подсеть
пользователей. Подсети пользователей — сети всех адресов вне блока: по ним сверка судит, годен ли пир (прежняя
сверка подсетью пира не ограничивала, и пир второй подсети чужим не был); адрес нового устройства берётся из первой.
"""
from __future__ import annotations

import ipaddress
from typing import Final, Sequence

from awgbot.proto.types import IfAddr4, Net4

PROBE_NET: Final = ipaddress.IPv4Network("169.254.88.0/24")


def user_subnet(iface_addrs: Sequence[IfAddr4]) -> Net4 | None:
    """Подсеть, из которой выдаются адреса устройств: первый адрес вне блока зондов; нет такого — `None`."""
    nets = user_nets(iface_addrs)
    return nets[0] if nets else None


def user_nets(iface_addrs: Sequence[IfAddr4]) -> list[Net4]:
    """Подсети пользователей интерфейса: сети всех адресов вне блока зондов по порядку, без повторов; адрес не
    разобрать — мимо."""
    out: list[Net4] = []
    for a in iface_addrs:
        if _is_probe(str(a)):
            continue
        try:
            net = Net4(str(ipaddress.IPv4Interface(_value(str(a))).network))
        except ValueError:
            continue
        if net not in out:
            out.append(net)
    return out


def probes_apart(addr_values: Sequence[str]) -> bool:
    """Правило зондов действует на интерфейсе: ни одна подсеть пользователей блок не пересекает. Судится по
    значениям строк `Address` как записаны (`lanes.values`), а не по прошедшим проверку формы: подсети
    пользователей — значения вне блока, в том числе IPv6, мусор и адрес без длины префикса; таких нет — все
    значения (все в блоке — они сами). Значение без префикса — свой `/32`; IPv6 и не разобранное блок не
    пересекают. Пересекает — адрес блока может быть адресом пользователя, и пир с одними адресами блока сверяется
    как любой чужой: пропустить его значило бы оставить чужой доступ без тревоги."""
    addrs = [_value(str(a)) for a in addr_values]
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


__all__ = ["PROBE_NET", "probe_route", "probes_apart", "user_nets", "user_subnet"]
