"""nodes.py — имена узлов кворума: `a`, `b` — серверы линий; `a12` — шлюз стороны `a` в слоте 12.
"""
from __future__ import annotations

from typing import Annotated, Final, Literal

from awgbot.proto.types import Max

Side = Literal["a", "b"]
Node = Annotated[str, Max(3)]
MAX_SLOT: Final = 58                     # предел номера слота в имени узла (адресный план блока зондов)


def parse_node(node: str) -> tuple[Side, int]:
    """(сторона, слот; у сервера — 0). Мусор или слот выше `MAX_SLOT` — `ValueError`."""


def is_server(node: str) -> bool: ...


def gateway_node(side: Side, slot: int) -> Node: ...


def server_node(side: Side) -> Node: ...


def other_side(side: Side) -> Side: ...


__all__ = ["MAX_SLOT", "Node", "Side", "gateway_node", "is_server", "other_side", "parse_node", "server_node"]
