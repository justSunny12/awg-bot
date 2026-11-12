"""_ports.py — что сервисам соседних сетей на шлюзе нужно от прежнего слоя.

Общие порты хоста — в `agent/gw/host/_ports.py`; здесь — шаги, которые тело
зовёт через объект сервисов (их подменяют тесты и соседи), и сборка файла
dnsmasq получателя (единственная точка, где данные с чужой машины становятся
конфигом: её подменяют тесты на прежнем модуле).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, Sequence

from awgbot.agent.gw.host._ports import Check, Files, Guard, Kinds, Memory, Rec, StateDb, Times

__all__ = ["Check", "Dnsmasq", "Files", "Guard", "Hooks", "Kinds", "Memory", "Ports", "Rec", "StateDb", "Times"]


class Hooks(Protocol):
    """Шаги и соседи, которые прежний слой даёт подменить на своём экземпляре:
    тело зовёт их здесь, прежний метод с тем же именем — тело модуля напрямую."""

    def services_active(self) -> bool: ...
    def services_local(self) -> list[Rec]: ...
    def services_peer(self) -> Rec: ...
    def apply_peer_services(self, digest: str, items: Any) -> Rec: ...
    def _reassert_throttled(self, why: str) -> bool: ...


class Dnsmasq(Protocol):
    def render(self, items: list[Rec], own_nets: Sequence[str], digest: str) -> str:
        """Файл записей соседей для dnsmasq из шаблона; пусто — записей нет."""


@dataclass(frozen=True)
class Ports:
    hooks: Hooks
    db: StateDb
    mem: Memory
    guard: Guard
    files: Files
    kinds: Kinds
    times: Times
    dnsmasq: Dnsmasq
