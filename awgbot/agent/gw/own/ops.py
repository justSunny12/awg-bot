"""ops.py — свои списки шлюза, общие для всех шлюзов, и повтор после поломки.

Тела — функциями по частям (`_events`, `_apply`, `_status`, `_nudge`); здесь —
исполнитель с прежними именами для прежнего слоя (ответы — прежние словари).
"""
from __future__ import annotations

from typing import Any, Final, Iterable

from awgbot.agent.gw.own import _apply, _events, _nudge, _status
from awgbot.agent.gw.own._ports import Check, Ports, Rec
from awgbot.agent.gw.own.keys import _OWN_NUDGE_KEY
from awgbot.agent.gw.svc.keys import _SVC_NUDGE_KEY
from awgbot.agent.kernel.clock import Clock

__all__ = ["Own", "Ports"]


class Own:
    def __init__(self, *, clock: Clock, ports: Ports) -> None:
        self.clock: Final = clock
        self.p: Final = ports

    # ── очередь правок ──────────────────────────────────────────────────────
    def own_active(self) -> bool:
        return _events.own_active(self)

    def own_base(self) -> Rec:
        return _events.own_base(self)

    def pending_raw(self) -> Rec:
        return _events.pending_raw(self)

    def run_id(self) -> str:
        return _events.run_id(self)

    def pending_set(self, p: Rec) -> None:
        _events.pending_set(self, p)

    def own_local(self) -> dict[str, str] | None:
        return _events.own_local(self)

    def add_events(self, changes: Iterable[Any], init: bool = False) -> list[list[Any]]:
        return _events.add_events(self, changes, init)

    def own_unsent(self) -> bool:
        return _events.own_unsent(self)

    def own_reconcile(self) -> bool:
        return _events.own_reconcile(self)

    def own_pending_events(self) -> tuple[str, list[Any]]:
        return _events.own_pending_events(self)

    def own_applied_hash(self) -> str:
        return _events.own_applied_hash(self)

    def own_rejected_in(self, rej: Any) -> None:
        _events.own_rejected_in(self, rej)

    # ── канон сервера ───────────────────────────────────────────────────────
    def apply_own_lists(self, body: Rec) -> Rec:
        return _apply.apply_own_lists(self, body)

    def own_fill(self, domains: list[str]) -> tuple[bool, str]:
        return _apply.own_fill(self, domains)

    def own_retry(self) -> Rec | None:
        return _apply.own_retry(self)

    def own_status(self) -> tuple[Rec, list[Check]]:
        return _status.own_status(self)

    # ── повтор после поломки на шлюзе ───────────────────────────────────────
    def nudge_note(self, key: str, err: str) -> None:
        _nudge.nudge_note(self.p.db, self.p.times, self.clock, key, err)

    def nudge_due(self, key: str) -> bool:
        return _nudge.nudge_due(self.p.db, self.p.times, self.clock, key)

    def own_nudge_due(self) -> bool:
        return self.nudge_due(_OWN_NUDGE_KEY) or _nudge.nudge_on_fact(
            self.p.db, self.p.times, self.clock, _OWN_NUDGE_KEY, _apply.NO_FILES, self._own_files_back)

    def _own_files_back(self) -> bool:
        """Файлы своих списков на месте при включённом VPN-транзите."""
        return bool(self.p.guard.lan_mode()) and self.p.hooks.own_local() is not None

    def services_nudge_due(self) -> bool:
        return self.nudge_due(_SVC_NUDGE_KEY)
