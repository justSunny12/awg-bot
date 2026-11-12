"""_ports.py — что своим спискам шлюза нужно от прежнего слоя.

Общие порты хоста — в `agent/gw/host/_ports.py`; здесь — шаги, которые тело
зовёт через объект сервисов (их подменяют тесты и соседи), метка запуска и
склонение числа для строки монитора.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from awgbot.agent.gw.host._ports import Check, Files, Guard, Kinds, Memory, Rec, StateDb, Times

__all__ = ["Check", "Files", "Guard", "Hooks", "Kinds", "Memory", "Plural", "Ports", "Rec", "Run", "StateDb", "Times"]


class Hooks(Protocol):
    """Шаги и соседи, которые прежний слой даёт подменить на своём экземпляре:
    тело зовёт их здесь, прежний метод с тем же именем — тело модуля напрямую."""

    def own_active(self) -> bool: ...
    def own_base(self) -> Rec: ...
    def own_local(self) -> dict[str, str] | None: ...
    def own_rejected_in(self, rej: Any) -> None: ...
    def apply_own_lists(self, body: Rec) -> Rec: ...
    def _reassert_throttled(self, why: str) -> bool: ...


class Run(Protocol):
    """Метка запуска процесса для номеров своих правок — общая на класс сервисов
    (новый экземпляр того же процесса продолжает ту же нумерацию)."""

    def get(self) -> str: ...
    def set(self, run: str) -> None: ...


class Plural(Protocol):
    def __call__(self, n: int, one: str, few: str, many: str) -> str: ...


@dataclass(frozen=True)
class Ports:
    hooks: Hooks
    db: StateDb
    mem: Memory
    guard: Guard
    files: Files
    kinds: Kinds
    times: Times
    run: Run
    plural: Plural
