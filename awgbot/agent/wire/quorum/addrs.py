"""addrs.py — адресный план блока зондов кворума 169.254.88.0/24 (тот же, что у выпуска 4.2.0: адреса стоят в
конфигах хостов): линия `a` — 169.254.88.0/26, линия `b` — 169.254.88.64/26 (остаток блока не занят); ответчик
сервера линии — первый адрес её /26 (клон у второй стороны — второй), узлы — по номеру слота.

Правило «пир интерфейса — зонд, а не устройство» и подсеть
пользователей интерфейса — `agent/quorum.model` (`is_probe_peer`, `user_subnet`, `probe_rule_on`).
"""
from __future__ import annotations

from ipaddress import IPv4Network, ip_address, ip_interface, ip_network
from typing import Final, Sequence

from awgbot.agent.wire.quorum.nodes import MAX_SLOT, Node, Side, other_side
from awgbot.proto.types import Addr4, IfAddr4

PROBE_NET: Final[IPv4Network] = IPv4Network("169.254.88.0/24")


def line_net(side: Side) -> IPv4Network:
    if side == "a":
        return IPv4Network("169.254.88.0/26")
    if side == "b":
        return IPv4Network("169.254.88.64/26")
    raise ValueError("side")


def responder_addr(side: Side, clone: bool = False) -> Addr4:
    return _at(side, 2 if clone else 1)


def responder_cidr(side: Side, clone: bool = False) -> IfAddr4:
    """Второй адрес интерфейса пользователей под ответчик (`/26` линии)."""
    return IfAddr4(f"{responder_addr(side, clone)}/{line_net(side).prefixlen}")


def node_addr(side: Side, node: Node) -> Addr4:
    # .1 ответчик основы линии, .2 ответчик на клоне в зоне второго сервера, .3 зонд сервера линии, .4 зонд
    # второго сервера, .4 + N — зонд шлюза линии в слоте N (слот выше MAX_SLOT в /26 не помещается)
    n = str(node or "")
    if n == side:
        return _at(side, 3)
    if n == other_side(side):
        return _at(side, 4)
    if len(n) >= 2 and n[0] == side and n[1:].isdigit():
        slot = int(n[1:])
        if 1 <= slot <= MAX_SLOT:
            return _at(side, 4 + slot)
        raise ValueError("slot")
    raise ValueError("node")


def node_of_addr(side: Side, ip: str) -> Node:
    """Узел по адресу источника пробы; не адрес узла линии — пусто."""
    try:
        k = int(ip_address(_value(ip))) - int(line_net(side).network_address)
    except ValueError:
        return ""
    if k == 3:
        return side
    if k == 4:
        return other_side(side)
    if 5 <= k <= 4 + MAX_SLOT:
        return f"{side}{k - 4}"
    return ""


def is_probe(ip: str) -> bool:
    """Адрес (с длиной префикса или без) — в блоке; мусор и IPv6 — нет."""
    try:
        addr = ip_interface(_value(ip)).ip
    except ValueError:
        return False
    return addr.version == 4 and addr in PROBE_NET


def in_block(allowed: Sequence[str] | str) -> bool:
    """Разрешённые адреса пира — маршруты целиком внутри блока."""
    vals = _values(allowed)
    return bool(vals) and all(_route_in_block(v) for v in vals)


def _value(v: str) -> str:
    """Значение конфига без комментария в конце строки (`… # кворум`) и пробелов."""
    return str(v or "").split("#", 1)[0].strip()


def _values(lines: Sequence[str] | str) -> list[str]:
    """Значения через запятую из одной или нескольких строк."""
    seq = [lines] if isinstance(lines, str) else list(lines)
    return [x.strip() for line in seq for x in _value(line).split(",") if x.strip()]


def _route_in_block(v: str) -> bool:
    """Значение AllowedIPs — маршрут: в блоке, только если вся его сеть внутри блока (169.254.88.9/0 — маршрут на
    весь интернет, не зонд)."""
    try:
        net = ip_network(_value(v), strict=False)
    except ValueError:
        return False
    return isinstance(net, IPv4Network) and net.subnet_of(PROBE_NET)


def _at(side: Side, k: int) -> Addr4:
    return Addr4(str(line_net(side).network_address + k))


__all__ = ["PROBE_NET", "in_block", "is_probe", "line_net", "node_addr", "node_of_addr", "responder_addr",
           "responder_cidr"]
