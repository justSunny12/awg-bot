"""watch.py — часть пакета migration (см. __init__): поздравление пользователю, тик
первых хендшейков, доклад о готовности — прежние имена над модулем переезда агента.

Модуль отвечает фактами (кому сказать «переехал», готовность когорты); событие
из них выпускается здесь: адресат — тот, у кого конфиг на руках (держатель
переданного устройства, иначе владелец), как решил модуль.
"""
from __future__ import annotations

from awgbot.proto import events as ev


def _hello(services, dev) -> None:
    """Поздравление по устройству, о котором модуль сказал «переехало»: адресат — по той же
    развилке, что у модуля (держатель переданного устройства, иначе владелец)."""
    from awgbot.agent.enums import FriendStatus
    from awgbot.domain.services import eventto      # пакет services сам собирается из этого миксина
    if dev.friend_status == FriendStatus.ACTIVE and dev.friend_tg_id:
        to = eventto.holder(services, dev)
    else:
        to = eventto.user(services, services.db.get_client(dev.client_id))
    if to is None:
        return
    services.agent.events.emit(ev.evt_migration_device_moved, "", {"device": eventto.ref(dev)}, to=[to])


class MigrationWatchMixin:
    """Поздравление, тик первых хендшейков, доклад о готовности."""

    def migration_greeting(self, dev) -> None:
        """Поздравление «всё получилось» по устройству, если оно уместно (кому —
        решает модуль). Громким не помечаем — в тихие часы уйдёт беззвучно, как и
        всё, что не требует немедленной реакции."""
        fact = self.agent.migration._greeting(dev)
        if fact is not None:
            _hello(self, dev)

    def migration_watch(self) -> list:
        """Частый тик: поздравить переехавших; уведомлений не возвращает (события — в очереди)."""
        for dev, _fact in self.agent.migration._moved():
            _hello(self, dev)
        return []

    def migration_ready_alerts(self) -> list:
        """Все живые пиры переехали — сказать администратору один раз (когда —
        решает модуль)."""
        p = self.agent.migration.ready()
        if p is not None:
            self.agent.events.emit(ev.evt_migration_ready, "", {
                "profiles_done": int(p.clients_done), "profiles_total": int(p.clients_total),
                "devices_done": int(p.devices_done), "devices_total": int(p.devices_total)})
        return []
