"""watch.py — часть пакета migration (см. __init__): поздравление пользователю, тик
первых хендшейков, доклад о готовности — прежние имена над модулем переезда агента.

Модуль отвечает фактами (кому сказать «переехал», готовность когорты); уведомления
из них — здесь, прежними функциями текста и с прежними событиями.
"""
from __future__ import annotations

from awgbot.common import config
from awgbot.proto import events as ev


def _hello(fact):
    from awgbot.domain.notices.migration import migration_hello
    from awgbot.domain.services import Notification
    return Notification(fact.to, migration_hello(fact.device), kind=ev.evt_migration_device_moved)


class MigrationWatchMixin:
    """Поздравление, тик первых хендшейков, доклад о готовности."""

    def migration_greeting(self, dev):
        """Notification «всё получилось» по устройству, если она уместна (кому —
        решает модуль). Громким не помечаем — в тихие часы уйдёт беззвучно, как и
        всё, что не требует немедленной реакции."""
        fact = self.agent.migration._greeting(dev)
        return None if fact is None else _hello(fact)

    def migration_watch(self) -> list:
        return [_hello(fact) for fact in self.agent.migration._watch()]

    def migration_ready_alerts(self) -> list:
        """Все живые пиры переехали — сказать администратору один раз (когда —
        решает модуль)."""
        from awgbot.domain.notices.migration import migration_ready
        from awgbot.domain.services import Notification
        p = self.agent.migration.ready()
        if p is None:
            return []
        return [Notification(config.ADMIN_ID, migration_ready(p), kind=ev.evt_migration_ready)]
