"""ops.py — сервисы соседних сетей на шлюзе: обзор mDNS своей сети и записи SMB соседей.

Тела — функциями (`_peers`); здесь — исполнитель с прежними именами для
прежнего слоя (ответы — прежние словари). Повтор после поломки и отложенное
до перезапуска обвязки — общие со своими списками (`agent/gw/own/_nudge.py`).
"""
from __future__ import annotations

from typing import Any, Final

from awgbot.agent.gw.svc import _peers
from awgbot.agent.gw.svc._ports import Check, Ports, Rec
from awgbot.agent.kernel.clock import Clock

__all__ = ["Ports", "Svc"]


class Svc:
    def __init__(self, *, clock: Clock, ports: Ports) -> None:
        self.clock: Final = clock
        self.p: Final = ports

    def services_active(self) -> bool:
        return _peers.services_active(self)

    def services_local(self) -> list[Rec]:
        return _peers.services_local(self)

    def services_scan(self) -> bool:
        return _peers.services_scan(self)

    def services_peer(self) -> Rec:
        return _peers.services_peer(self)

    def services_applied_hash(self) -> str:
        return _peers.services_applied_hash(self)

    def apply_peer_services(self, digest: str, items: Any) -> Rec:
        return _peers.apply_peer_services(self, digest, items)

    def services_retry(self) -> Rec | None:
        return _peers.services_retry(self)

    def services_status(self) -> tuple[Rec, list[Check]]:
        return _peers.services_status(self)
