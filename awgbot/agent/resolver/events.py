"""events.py — что выпускает модуль resolver: молчание и восстановление резолверов, предложение
перейти на свой резолвер, выключенная системная служба dnsmasq, порт 53 своего экземпляра держит не он.

«Один раз» — свои отметки модуля: `resolver.users_told` (ключ «тревога сказана» резолвера
пользователей, ставится выпуском), `resolver.bind_told` (отпечаток сказанной беды привязки экземпляра, ставится
выпуском), `resolver.admin_told` (то же у резолвера администратора, ставится
доставкой — действия `resolver.admin_alert_armed` / `_disarmed`), `resolver.decision` (предложение
гаснет записанным решением администратора).
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.kernel.events import Ack, Row
from awgbot.agent.resolver.store import Store
from awgbot.proto.events import (evt_dns_admin_resolver_down, evt_dns_admin_resolver_restored, evt_dns_bind_failed,
                                 evt_dns_bind_restored, evt_dns_private_offered, evt_dns_resolver_down, evt_dns_resolver_restored,
                                 evt_dns_system_dnsmasq_disabled)

EMITS: Final = (evt_dns_admin_resolver_down, evt_dns_admin_resolver_restored, evt_dns_bind_failed, evt_dns_bind_restored,
                evt_dns_private_offered,
                evt_dns_resolver_down, evt_dns_resolver_restored, evt_dns_system_dnsmasq_disabled)
ARMED: Final = "resolver.admin_alert_armed"
DISARMED: Final = "resolver.admin_alert_disarmed"
ACKS: Final = frozenset({ARMED, DISARMED})
ONCE: Final = frozenset({"resolver.users_told", "resolver.admin_told", "resolver.bind_told", "resolver.decision"})


def acks(store: Store) -> Mapping[str, Ack]:
    def mark(on: bool) -> Ack:
        def run(row: Row) -> None:
            store.admin_alert_put(on)
        return Ack(run)
    return {ARMED: mark(True), DISARMED: mark(False)}


__all__ = ["ACKS", "ARMED", "DISARMED", "EMITS", "ONCE", "acks"]
