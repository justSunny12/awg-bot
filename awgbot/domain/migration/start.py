"""start.py — часть пакета migration (см. __init__): когорта, включение рычага,
рождение двойников — прежние имена над модулем переезда агента."""
from __future__ import annotations

import sqlite3

from awgbot.agent.migration.ops import Conflict

from .common import MigrationStart


def create_twin(db, *args, **kw) -> int:
    """Строка двойника слоем базы `db`; отказ уникальности — исключением модуля
    (`Conflict` с исходным отказом базы: по нему резерв узнаёт свой отказ следования)."""
    try:
        return db.create_device(*args, **kw)
    except sqlite3.IntegrityError as e:
        raise Conflict(str(e), e) from e


class MigrationStartMixin:
    """Когорта, включение рычага, рождение двойников."""

    def migration_start_preview(self) -> tuple[int, int, int]:
        return self.agent.migration._start_preview()

    def migration_start(self) -> MigrationStart:
        return self.agent.migration._start()

    def _birth_twin(self, dev) -> int:
        # зовёт и выдача устройства в окне переезда (порт модуля устройств)
        return self.agent.migration._birth_twin(dev)

    def migration_dedup_twins(self) -> int:
        return self.agent.migration.dedup_twins()
