"""
migration/ — переезд профилей на второй интерфейс: прежние имена методов над
модулем переезда агента (`agent/migration/`), порты модуля —
`domain/services/agentports_migration.py`. Своей логики у пакета нет, кроме
текстов уведомлений: модуль отвечает фактами, уведомления строит переходник
прежними функциями текста.

Части: common — журнал, ключи состояния, итоги включения и прогресса, тип
отказа (те же объекты, что у модуля); state — состояние рычага и подготовка
второго интерфейса; start — когорта, включение рычага, рождение двойников;
report — прогресс и обзор по когорте; watch — поздравление пользователю, тик
первых хендшейков, доклад о готовности; exits — выходы: отмена, завершение,
повышение интерфейса.

MigrationMixin — составной миксин частей под прежним именем.
"""
from __future__ import annotations

from .common import log, _STATE_KEY, STATE_RUNNING, STATE_OFF, LIVE_DAYS, MigrationStart, MigrationProgress, ServiceErrorMigration
from .state import MigrationStateMixin
from .start import MigrationStartMixin
from .report import MigrationReportMixin
from .watch import MigrationWatchMixin
from .exits import MigrationExitsMixin


class MigrationMixin(MigrationStateMixin, MigrationStartMixin, MigrationReportMixin,
                     MigrationWatchMixin, MigrationExitsMixin):
    """Механика переезда. Подмешивается в Services."""


__all__ = ["MigrationMixin", "MigrationStateMixin", "MigrationStartMixin",
           "MigrationReportMixin", "MigrationWatchMixin", "MigrationExitsMixin",
           "MigrationStart", "MigrationProgress", "ServiceErrorMigration",
           "log", "_STATE_KEY", "STATE_RUNNING", "STATE_OFF", "LIVE_DAYS"]
