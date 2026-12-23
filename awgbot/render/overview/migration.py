"""migration.py — слова обзора «🚚 Переезд»: шапка с меняющимися параметрами, запись профиля.

Параметры — только те, что меняются («было → стало»): порт, подсеть, поколение AWG; одинаковые не называем.
Профиль, переехавший целиком, — текстом: смотреть в нём нечего.
"""
from __future__ import annotations

from typing import Final

from awgbot.render.overview import progress
from awgbot.render.screen import head
from awgbot.render.textfmt.base import plain_ip

EMPTY: Final = "Переезжать некому"


def params(port: tuple[int, int] | None, subnet: tuple[str, str] | None, generation: tuple[int, int] | None) -> str:
    """«порт 43125 → 51821 · подсеть 10.8.1.0/24 → 10.9.1.0/24 · поколение AWG gen1 → gen2»; `None` — не меняется
    (или не узнать)."""
    parts = []
    if port is not None:
        parts.append(f"порт {port[0]} → {port[1]}")
    if subnet is not None:
        parts.append(f"подсеть {plain_ip(subnet[0])} → {plain_ip(subnet[1])}")
    if generation is not None:
        parts.append(f"поколение AWG gen{generation[0]} → gen{generation[1]}")
    return " · ".join(parts)


def header(changes: str, label: str) -> str:
    """«🚚 Переезд · порт … · стр. 1 из 3»."""
    return head(progress.TITLE, meta=[changes, label])


def row(who: str, done: int, total: int) -> str:
    """«⏳ Ксюша: 1 из 2 устройств» (имя — ссылкой на переезд профиля) или «🟢 Боря: 1 из 1 устройства»; `who` —
    готовая разметка."""
    return f"{'🟢' if done == total else '⏳'} {who}: {progress.of(done, total)}"


__all__ = ["EMPTY", "header", "params", "row"]
