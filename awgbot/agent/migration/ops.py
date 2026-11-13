"""ops.py — переезд профилей на второй интерфейс: исполнитель частей модуля.

Тела — функциями по частям (`_state`, `_start`, `_report`, `_watch`, `_exits`,
`_promote`); здесь — операции договора `api.Api` в его типах (перевод итогов тел и
отказы кодами — `_contract`) и для прежнего слоя исполнитель с прежними именами без
приставки области (ответы — прежние объекты, отказы — `ServiceErrorMigration`
прежними словами, уведомления — фактами: кому сказать «переехал» и готовность
когорты). Где имя операции договора совпало с прежним именем, а ответ другой,
прежний метод — закрытый (`_start`, `_progress`, …): его зовут переходник прежнего
слоя и тела. Отметка перезапуска, имя повышенного интерфейса и уборка лишних
двойников отвечают договору и прежнему слою одним и тем же.
"""
from __future__ import annotations

from typing import Annotated, Any, Final, Optional

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter, LogEmitter
from awgbot.agent.migration import _contract
from awgbot.agent.migration import _exits as part_exits
from awgbot.agent.migration import _promote as part_promote
from awgbot.agent.migration import _report as part_report
from awgbot.agent.migration import _start as part_start
from awgbot.agent.migration import _state as part_state
from awgbot.agent.migration import _watch as part_watch
from awgbot.agent.migration._common import Greeting, MigrationProgress, MigrationStart, ServiceErrorMigration
from awgbot.agent.migration._ports import Conflict, HostError, Host, IfaceFailed, Ports, ScriptFailed
from awgbot.agent.migration.model import (DeviceName, DeviceRow, Finished, FinishPreview, MigrationState, Moved,
                                          Overview, Prepared, ProfileProgress, Progress, Started, StartPreview,
                                          WatchFacts)
from awgbot.agent.migration.store import Store
from awgbot.proto.types import Max, Port

__all__ = ["Conflict", "HostError", "IfaceFailed", "Migration", "Ports", "ScriptFailed", "ServiceErrorMigration"]


class Migration:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports, events: Emitter | None = None) -> None:
        self.store: Final = Store(kernel)
        self.kernel: Final = kernel
        self.clock: Final = clock
        self.p: Final = ports
        self.events: Final[Emitter] = events if events is not None else LogEmitter()

    # ── договор: состояние и обзор ───────────────────────────────────────────
    def state(self) -> MigrationState:
        return _contract.state(self)

    def progress(self) -> Progress:
        return _contract.progress(part_report.progress(self))

    def pending(self) -> list[DeviceName]:
        return _contract.names(part_report.pending(self))

    def overview(self) -> Overview:
        return _contract.overview(part_report.overview(self))

    def profile_devices(self, profile: ProfileId) -> list[DeviceRow]:
        return _contract.profile_devices(part_report.profile_devices(self, profile))

    def profile_progress(self, profile: ProfileId) -> ProfileProgress:
        return _contract.profile_progress(part_report.profile_progress(self, profile))

    def start_preview(self) -> StartPreview:
        return _contract.start_preview(part_start.start_preview(self))

    def finish_preview(self) -> FinishPreview:
        return _contract.finish_preview(self)

    def moved_devices(self) -> list[DeviceId]:
        return [int(d.id) for d in part_exits.moved_devices(self)]

    def orphans(self) -> list[DeviceId]:
        return [int(d.id) for d in part_exits.orphans(self)]

    def orphan_names(self) -> list[DeviceName]:
        return _contract.orphan_names(self)

    # ── договор: действия администратора ─────────────────────────────────────
    def prepare(self, port: Port | None, subnet_prefix: Annotated[str, Max(15)]) -> Prepared:
        return _contract.prepare(self, port, subnet_prefix)

    def start(self) -> Started:
        return _contract.start(self)

    def cancel(self) -> int:
        return _contract.cancel(self)

    def finish(self) -> Finished:
        return _contract.finish(self)

    def dedup_twins(self) -> int:
        """И договору, и прежнему слою: отказов у тела нет, ответ — число."""
        return part_start.dedup_twins(self)

    # ── договор: соседям и тактам своего процесса ───────────────────────────
    def watch(self) -> WatchFacts:
        return _contract.watch(self)

    def greeting(self, device: DeviceId) -> Moved | None:
        return _contract.greeting(self, device)

    def birth_twin(self, device: DeviceId) -> DeviceId:
        return _contract.birth_twin(self, device)

    def restart_done(self) -> None:
        """И договору, и прежнему слою."""
        part_promote.restart_done(self)

    def promoted_pop(self) -> Annotated[str, Max(32)]:
        """И договору, и прежнему слою."""
        return part_promote.promoted_pop(self)

    # ── прежний слой: состояние и подготовка ─────────────────────────────────
    def available(self) -> bool:
        return part_state.available(self)

    def _state(self) -> str:
        return part_state.state(self)

    def running(self) -> bool:
        return part_state.running(self)

    def generation_driven(self) -> bool:
        return part_state.generation_driven(self)

    def blocked_reason(self) -> str:
        return part_state.blocked_reason(self)

    def _prepare(self, port: Optional[int] = None, subnet_prefix: str = "") -> dict[str, str]:
        return part_state.prepare(self, port, subnet_prefix)

    # ── прежний слой: когорта и включение ────────────────────────────────────
    def migratable(self) -> list[Any]:
        return part_start.migratable(self)

    def _start_preview(self) -> tuple[int, int, int]:
        return part_start.start_preview(self)

    def _start(self) -> MigrationStart:
        return part_start.start(self)

    def _birth_twin(self, dev: Any) -> int:
        return part_start.birth_twin(self, dev)

    # ── прежний слой: прогресс ───────────────────────────────────────────────
    def _progress(self) -> MigrationProgress:
        return part_report.progress(self)

    def _pending(self) -> list[tuple[str, str]]:
        return part_report.pending(self)

    def _overview(self) -> dict[str, Any]:
        return part_report.overview(self)

    def _profile_devices(self, client_id: int) -> list[tuple[Any, bool, int]]:
        return part_report.profile_devices(self, client_id)

    def _profile_progress(self, client_id: int) -> tuple[int, int, int]:
        return part_report.profile_progress(self, client_id)

    # ── прежний слой: поздравление, тик, готовность ──────────────────────────
    def _greeting(self, dev: Any) -> Optional[Greeting]:
        return part_watch.greeting(self, dev)

    def _greet(self, dev: Any) -> Optional[Greeting]:
        return part_watch.greet(self, dev)

    def _watch(self) -> list[Greeting]:
        return part_watch.watch(self)

    def _moved(self) -> list[tuple[Any, Greeting]]:
        return part_watch.moved(self)

    def ready(self) -> Optional[MigrationProgress]:
        return part_watch.ready(self)

    # ── прежний слой: выходы ─────────────────────────────────────────────────
    def _cancel(self) -> int:
        return part_exits.cancel(self)

    def _moved_devices(self) -> list[Any]:
        return part_exits.moved_devices(self)

    def _finish_preview(self) -> tuple[int, list[str], list[str]]:
        return part_exits.finish_preview(self)

    def _orphans(self) -> list[Any]:
        return part_exits.orphans(self)

    def _finish(self) -> tuple[int, list[str], list[str]]:
        return part_exits.finish(self)

    def promote(self) -> str:
        return part_promote.promote(self)

    def restart_pending(self) -> str:
        return part_promote.restart_pending(self)

    # ── хост без экземпляра ──────────────────────────────────────────────────
    @staticmethod
    def retire_interface(host: Host, name: str) -> None:
        part_promote.retire_interface(host, name)

    @staticmethod
    def prune_old_kernel_builds(host: Host) -> None:
        part_promote.prune_old_kernel_builds(host)
