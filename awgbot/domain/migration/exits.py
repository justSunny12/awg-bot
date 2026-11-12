"""exits.py — часть пакета migration (см. __init__): выходы — отмена, завершение,
повышение второго интерфейса до основного — прежние имена над модулем переезда
агента.

Снятие интерфейса и уборка прежних сборок ядра — шаги, которые прежний слой даёт
подменить на своём экземпляре и зовёт без него (с класса): модуль зовёт их через
порт, а они — тело модуля над портом хоста.
"""
from __future__ import annotations

from awgbot.agent.migration.ops import Migration as _M


class MigrationExitsMixin:
    """Выходы: отмена, завершение, повышение интерфейса."""

    def migration_cancel(self) -> int:
        return self.agent.migration._cancel()

    def migration_moved_devices(self) -> list:
        return self.agent.migration._moved_devices()

    def migration_finish_preview(self) -> tuple[int, list[str], list[str]]:
        return self.agent.migration._finish_preview()

    def migration_orphan_twins(self) -> list:
        return self.agent.migration._orphans()

    def migration_finish(self) -> tuple[int, list[str], list[str]]:
        return self.agent.migration._finish()

    def _promote_migration_interface(self) -> str:
        return self.agent.migration.promote()

    def migration_restart_pending(self) -> str:
        return self.agent.migration.restart_pending()

    def migration_restart_done(self) -> None:
        self.agent.migration.restart_done()

    @staticmethod
    def _prune_old_kernel_builds() -> None:
        from awgbot.domain.services.agentports_migration import Host
        _M.prune_old_kernel_builds(Host())

    @staticmethod
    def _retire_interface(name: str) -> None:
        from awgbot.domain.services.agentports_migration import Host
        _M.retire_interface(Host(), name)

    def pop_promoted_iface(self) -> str:
        return self.agent.migration.promoted_pop()
