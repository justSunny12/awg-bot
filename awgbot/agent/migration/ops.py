"""ops.py — переезд профилей на второй интерфейс: исполнитель частей модуля.

Тела — функциями по частям (`_state`, `_start`, `_report`, `_watch`, `_exits`,
`_promote`);
здесь — исполнитель с прежними именами без приставки области для прежнего слоя
(ответы — прежние объекты, отказы — `ServiceErrorMigration` прежними словами,
уведомления — фактами: кому сказать «переехал» и готовность когорты).
"""
from __future__ import annotations

from typing import Any, Final, Optional

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.migration import _exits, _promote, _report, _start, _state, _watch
from awgbot.agent.migration._common import Greeting, MigrationProgress, MigrationStart, ServiceErrorMigration
from awgbot.agent.migration._ports import Conflict, HostError, Host, IfaceFailed, Ports, ScriptFailed
from awgbot.agent.migration.store import Store

__all__ = ["Conflict", "HostError", "IfaceFailed", "Migration", "Ports", "ScriptFailed", "ServiceErrorMigration"]


class Migration:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports) -> None:
        self.store: Final = Store(kernel)
        self.clock: Final = clock
        self.p: Final = ports

    # ── состояние и подготовка ───────────────────────────────────────────────
    def available(self) -> bool:
        return _state.available(self)

    def state(self) -> str:
        return _state.state(self)

    def running(self) -> bool:
        return _state.running(self)

    def generation_driven(self) -> bool:
        return _state.generation_driven(self)

    def blocked_reason(self) -> str:
        return _state.blocked_reason(self)

    def prepare(self, port: Optional[int] = None, subnet_prefix: str = "") -> dict[str, str]:
        return _state.prepare(self, port, subnet_prefix)

    # ── когорта и включение ──────────────────────────────────────────────────
    def migratable(self) -> list[Any]:
        return _start.migratable(self)

    def start_preview(self) -> tuple[int, int, int]:
        return _start.start_preview(self)

    def start(self) -> MigrationStart:
        return _start.start(self)

    def birth_twin(self, dev: Any) -> int:
        return _start.birth_twin(self, dev)

    def dedup_twins(self) -> int:
        return _start.dedup_twins(self)

    # ── прогресс ─────────────────────────────────────────────────────────────
    def progress(self) -> MigrationProgress:
        return _report.progress(self)

    def pending(self) -> list[tuple[str, str]]:
        return _report.pending(self)

    def overview(self) -> dict[str, Any]:
        return _report.overview(self)

    def profile_devices(self, client_id: int) -> list[tuple[Any, bool, int]]:
        return _report.profile_devices(self, client_id)

    def profile_progress(self, client_id: int) -> tuple[int, int, int]:
        return _report.profile_progress(self, client_id)

    # ── поздравление, тик, готовность ────────────────────────────────────────
    def greeting(self, dev: Any) -> Optional[Greeting]:
        return _watch.greeting(self, dev)

    def watch(self) -> list[Greeting]:
        return _watch.watch(self)

    def ready(self) -> Optional[MigrationProgress]:
        return _watch.ready(self)

    # ── выходы ───────────────────────────────────────────────────────────────
    def cancel(self) -> int:
        return _exits.cancel(self)

    def moved_devices(self) -> list[Any]:
        return _exits.moved_devices(self)

    def finish_preview(self) -> tuple[int, list[str], list[str]]:
        return _exits.finish_preview(self)

    def orphans(self) -> list[Any]:
        return _exits.orphans(self)

    def finish(self) -> tuple[int, list[str], list[str]]:
        return _exits.finish(self)

    def promote(self) -> str:
        return _promote.promote(self)

    def restart_pending(self) -> str:
        return _promote.restart_pending(self)

    def restart_done(self) -> None:
        _promote.restart_done(self)

    def promoted_pop(self) -> str:
        return _promote.promoted_pop(self)

    # ── хост без экземпляра ──────────────────────────────────────────────────
    @staticmethod
    def retire_interface(host: Host, name: str) -> None:
        _promote.retire_interface(host, name)

    @staticmethod
    def prune_old_kernel_builds(host: Host) -> None:
        _promote.prune_old_kernel_builds(host)
