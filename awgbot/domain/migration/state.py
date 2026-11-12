"""state.py — часть пакета migration (см. __init__): состояние рычага и подготовка
второго интерфейса — прежние имена над модулем переезда агента."""
from __future__ import annotations

from typing import Optional


class MigrationStateMixin:
    """Состояние рычага и подготовка второго интерфейса."""

    def migration_available(self) -> bool:
        return self.agent.migration.available()

    def migration_generation_driven(self) -> bool:
        return self.agent.migration.generation_driven()

    def migration_blocked_reason(self) -> str:
        return self.agent.migration.blocked_reason()

    def migration_prepare(self, port: Optional[int] = None,
                          subnet_prefix: str = "") -> dict:
        return self.agent.migration._prepare(port, subnet_prefix)

    def migration_state(self) -> str:
        return self.agent.migration._state()

    def migration_running(self) -> bool:
        return self.agent.migration.running()
