"""nodes.py — имена узлов кворума: `a`, `b` — серверы линий; `a12` — шлюз стороны `a` в слоте 12.
"""
from __future__ import annotations

import re
from typing import Annotated, Final, Literal, cast

from awgbot.proto.types import Max

Side = Literal["a", "b"]
Node = Annotated[str, Max(3)]
MAX_SLOT: Final = 58                     # предел номера слота в имени узла (адресный план блока зондов)


def parse_node(node: str) -> tuple[Side, int]:
    """(сторона, слот; у сервера — 0). Мусор или слот выше `MAX_SLOT` — `ValueError`."""
    m = _NODE.fullmatch(node) if isinstance(node, str) else None
    if m is None:
        raise ValueError("node")
    slot = int(m.group(2) or 0)
    if slot > MAX_SLOT:
        raise ValueError("slot")
    return cast(Side, m.group(1)), slot


def is_server(node: str) -> bool:
    return node in _SIDES


def gateway_node(side: Side, slot: int) -> Node:
    if side not in _SIDES or not 1 <= int(slot) <= MAX_SLOT:
        raise ValueError("node")
    return f"{side}{int(slot)}"


def server_node(side: Side) -> Node:
    if side not in _SIDES:
        raise ValueError("node")
    return side


def other_side(side: Side) -> Side:
    if side == "a":
        return "b"
    if side == "b":
        return "a"
    raise ValueError("side")


__all__ = ["MAX_SLOT", "Node", "Side", "gateway_node", "is_server", "other_side", "parse_node", "server_node"]


_NODE: Final = re.compile(r"([ab])([1-9][0-9]?)?")
_SIDES: Final = ("a", "b")
