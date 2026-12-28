"""lannets.py — не принятые сервером подсети строками «как прислали — почему»: для ввода в настройках шлюза и для вопроса о
VPN за шлюзом."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from awgbot.agent.slots.model import LAN_SUBNETS_MAX
from awgbot.render.gateways import setup as words


def _field(one: Any, key: str) -> str:
    got = one.get(key) if isinstance(one, Mapping) else getattr(one, key, None)
    return "" if got is None else str(got)


def refused(listed: Any) -> list[str]:
    """Записи отказа — из ответа или из данных отказа (там — словари)."""
    return [words.refused(_field(r, "entry"), words.why(_field(r, "why"), other=_field(r, "other"), twin=_field(r, "twin"),
                                                         other_twin=_field(r, "other_twin"), most=LAN_SUBNETS_MAX))
            for r in listed or ()]


__all__ = ["refused"]
