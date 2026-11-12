"""common.py — часть пакета migration (см. __init__): журнал, ключи состояния,
итоги включения и прогресса, тип отказа механики и замок рычага — те же объекты,
что у модуля переезда агента (`agent/migration/_common.py`)."""
from __future__ import annotations

from awgbot.agent.migration._common import (LEVER, LIVE_DAYS, STATE_OFF, MigrationProgress, MigrationStart,
                                            ServiceErrorMigration, log)
# Константы состояния — те, что у слоя базы: фильтру видимости устройств состояние
# нужно прямо в запросе.
from awgbot.infra.db import MIGRATION_STATE_KEY as _STATE_KEY  # noqa: E402
from awgbot.infra.db import MIGRATION_RUNNING as STATE_RUNNING  # noqa: E402


__all__ = ["log", "_STATE_KEY", "STATE_RUNNING", "STATE_OFF", "LIVE_DAYS", "LEVER",
           "MigrationStart", "MigrationProgress", "ServiceErrorMigration"]
