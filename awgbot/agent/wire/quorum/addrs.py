"""addrs.py — адресный план блока зондов кворума 169.254.88.0/24: линия `a` — нижняя половина, `b` — верхняя;
ответчик сервера — первый адрес половины (клон у второй стороны — второй), узлы — по номеру слота.

Правило «пир интерфейса — зонд, а не устройство» и подсеть
пользователей интерфейса — `agent/quorum.model` (`is_probe_peer`, `user_subnet`, `probe_rule_on`).
"""
from __future__ import annotations

from ipaddress import IPv4Network
from typing import Final, Sequence

from awgbot.agent.wire.quorum.nodes import Node, Side
from awgbot.proto.types import Addr4, IfAddr4

PROBE_NET: Final[IPv4Network] = IPv4Network("169.254.88.0/24")


def line_net(side: Side) -> IPv4Network: ...


def responder_addr(side: Side, clone: bool = False) -> Addr4: ...


def responder_cidr(side: Side, clone: bool = False) -> IfAddr4:
    """Второй адрес интерфейса пользователей под ответчик (`/26` половины)."""


def node_addr(side: Side, node: Node) -> Addr4: ...


def node_of_addr(side: Side, ip: str) -> Node:
    """Узел по адресу источника пробы; не адрес узла линии — пусто."""


def is_probe(ip: str) -> bool:
    """Адрес (с длиной префикса или без) — в блоке; мусор и IPv6 — нет."""


def in_block(allowed: Sequence[str] | str) -> bool:
    """Разрешённые адреса пира — маршруты целиком внутри блока."""


__all__ = ["PROBE_NET", "in_block", "is_probe", "line_net", "node_addr", "node_of_addr", "responder_addr",
           "responder_cidr"]
