"""report.py — часть пакета migration (см. __init__): прогресс и обзор переезда по
замороженной когорте — прежние имена над модулем переезда агента."""
from __future__ import annotations

from .common import MigrationProgress


class MigrationReportMixin:
    """Прогресс и обзор по когорте."""

    def migration_progress(self) -> MigrationProgress:
        return self.agent.migration.progress()

    def migration_pending(self) -> list[tuple[str, str]]:
        return self.agent.migration.pending()

    def migration_overview(self) -> dict:
        return self.agent.migration.overview()

    def migration_client_devices(self, client_id: int) -> list[tuple]:
        return self.agent.migration.profile_devices(client_id)

    def migration_client_progress(self, client_id: int) -> tuple[int, int, int]:
        return self.agent.migration.profile_progress(client_id)
