"""ops.py — VPN-транзит шлюза: обвязка локальной сети, свои домены, фиды по каналу.

Тела — функциями по частям (`_status`, `_feeds`); здесь — исполнитель с
прежними именами для прежнего слоя (ответы — прежние; замечание о списках —
событием очереди `events`).
"""
from __future__ import annotations

from typing import Any, Final

from awgbot.agent.gw.lan import _feeds, _status
from awgbot.agent.gw.lan._ports import Check, Ports, Rec
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.events import Emitter, LogEmitter
from awgbot.agent.kernel.transit import Notification

__all__ = ["Lan", "Ports"]


class Lan:
    def __init__(self, *, clock: Clock, ports: Ports, events: Emitter | None = None) -> None:
        """`events` — очередь событий сборки; у объекта прежнего слоя без агента её нет —
        выпуск строкой журнала."""
        self.clock: Final = clock
        self.p: Final = ports
        self.events: Final[Emitter] = events if events is not None else LogEmitter()

    # ── локальная сеть без VPN ──────────────────────────────────────────────
    def upstream_verdict(self) -> bool | None:
        return _status.upstream_verdict(self)

    def lan_status(self) -> tuple[Rec, list[Check]]:
        return _status.lan_status(self)

    def lan_domains(self, cmd: str, domains: list[str]) -> tuple[bool, str]:
        return _status.lan_domains(self, cmd, domains)

    def lan_own_counts_refresh(self) -> None:
        _status.lan_own_counts_refresh(self)

    def lan_own_lists(self) -> list[tuple[str, str]]:
        return _status.lan_own_lists(self)

    def lan_lists_now(self) -> tuple[bool, str]:
        return _status.lan_lists_now(self)

    def lan_router_params(self) -> tuple[str, str]:
        return _status.lan_router_params(self)

    # ── фиды локальной сети по каналу ───────────────────────────────────────
    def lists_seen_at(self, written: str) -> str:
        return _feeds.lists_seen_at(self, written)

    def lan_feeds_applied_hash(self) -> str:
        return _feeds.lan_feeds_applied_hash(self)

    def lan_feeds_from_channel_fresh(self) -> bool:
        return _feeds.lan_feeds_from_channel_fresh(self)

    def lan_feeds_touch(self, digest: str = "") -> None:
        _feeds.lan_feeds_touch(self, digest)

    def apply_lan_feeds(self, digest: str, packed_b64: str) -> dict[str, Any]:
        return _feeds.apply_lan_feeds(self, digest, packed_b64)

    def lan_lists_update(self) -> list[Notification]:
        return _feeds.lan_lists_update(self)
