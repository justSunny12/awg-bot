"""_ports.py — что VPN-транзиту шлюза нужно от прежнего слоя.

Общие порты хоста — в `agent/gw/host/_ports.py`; здесь — шаги, которые тело
зовёт через объект сервисов (их подменяют тесты и соседи), и состояние канала.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol

from awgbot.agent.gw.host._ports import Check, Conf, Files, Guard, Kinds, Memory, Rec, StateDb, Times

__all__ = ["Channel", "Check", "Conf", "Files", "Guard", "Hooks", "Kinds", "Memory", "Ports", "Rec", "StateDb",
           "Times"]


class Channel(Protocol):
    online: bool


class Hooks(Protocol):
    """Шаги и соседи, которые прежний слой даёт подменить на своём экземпляре:
    тело зовёт их здесь, прежний метод с тем же именем — тело модуля напрямую."""

    @property
    def channel(self) -> Channel: ...

    def _reassert_throttled(self, why: str) -> bool: ...
    def lan_own_counts_refresh(self) -> None: ...
    def lan_feeds_applied_hash(self) -> str: ...
    def lan_feeds_from_channel_fresh(self) -> bool: ...
    def lan_lists_now(self) -> tuple[bool, str]: ...


@dataclass(frozen=True)
class Ports:
    hooks: Hooks
    db: StateDb
    mem: Memory
    guard: Guard
    files: Files
    kinds: Kinds
    times: Times
    conf: Callable[[], Conf]
