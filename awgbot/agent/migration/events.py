"""events.py — что выпускает модуль migration: «устройство переехало», готовность состава, «ядро ждёт переезда»,
«интерфейс стал основным». Действий «после доставки» нет; «один раз» — готовность состава (`migration.ready`:
отметка — ключ `migration_ready_announced`, её ставит такт в той же транзакции, что выпуск)."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import (evt_migration_device_moved, evt_migration_needed, evt_migration_promoted,
                                 evt_migration_ready)

EMITS: Final = (evt_migration_device_moved, evt_migration_needed, evt_migration_promoted, evt_migration_ready)
ACKS: Final = frozenset[str]()
ONCE: Final = frozenset({"migration.ready"})

__all__ = ["ACKS", "EMITS", "ONCE"]
