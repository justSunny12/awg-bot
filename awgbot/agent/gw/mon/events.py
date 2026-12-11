"""events.py — что выпускает модуль gw.mon: тревоги и отбои серий монитора и разовое слово о политике аплинка.

Действия после доставки `gw.mon.streak_armed` / `gw.mon.streak_disarmed` взводят и снимают «взведено» серии:
тревога считается сказанной только по факту доставки. Оба — `Ack.eager`: у шлюза без своего канала к
администратору (до /start или бот не работает) подтверждать некому, и тревога, не взведённая выпуском, выпускалась бы
каждым тактом; повтор безвреден. Серию действие узнаёт по виду события (вариант у тревоги линка — только звук).
"""
from __future__ import annotations

import logging
from typing import Final, Mapping

from awgbot.agent.gw.mon.model import Series
from awgbot.agent.gw.mon.store import Store
from awgbot.agent.kernel.events import Ack, Row
from awgbot.proto.events import (evt_gateway_link_down, evt_gateway_link_up, evt_gateway_plumbing_broken,
                                 evt_gateway_plumbing_restored, evt_gateway_tg_route_healed,
                                 evt_gateway_transit_broken, evt_gateway_transit_restored, evt_gateway_uplink_down,
                                 evt_gateway_uplink_up, evt_health_kernel_module_missing,
                                 evt_health_kernel_module_restored, evt_health_overheat, evt_health_overheat_cleared,
                                 evt_health_power_low, evt_health_power_restored)

log = logging.getLogger("awgbot.agent.gw.mon")

# серия → (событие тревоги, событие отбоя)
STREAK_EVENTS: Final[Mapping[Series, tuple[str, str]]] = {
    "link": (evt_gateway_link_down, evt_gateway_link_up),
    "egress": (evt_gateway_uplink_down, evt_gateway_uplink_up),
    "plumbing": (evt_gateway_plumbing_broken, evt_gateway_plumbing_restored),
    "lan": (evt_gateway_transit_broken, evt_gateway_transit_restored),
    "kernels": (evt_health_kernel_module_missing, evt_health_kernel_module_restored),
    "power": (evt_health_power_low, evt_health_power_restored),
    "temp": (evt_health_overheat, evt_health_overheat_cleared),
}
SERIES_OF: Final[Mapping[str, Series]] = {kind: s for s, pair in STREAK_EVENTS.items() for kind in pair}

EMITS: Final = (*(k for pair in STREAK_EVENTS.values() for k in pair), evt_gateway_tg_route_healed)
ARMED: Final = "gw.mon.streak_armed"
DISARMED: Final = "gw.mon.streak_disarmed"
ONCE: Final[frozenset[str]] = frozenset()


def acks(store: Store) -> Mapping[str, Ack]:
    """Действия после доставки над хранилищем модуля."""
    def mark(on: bool) -> Ack:
        def run(row: Row) -> None:
            series = SERIES_OF.get(row.kind)
            if series is None:
                # не серия монитора: повторять подтверждение бесполезно, отметке ставиться некуда
                log.error("шлюз: событие %s — не серия монитора, «взведено» не поставлено", row.kind)
                return
            store.armed_put(series, on)
        return Ack(run, eager=True)
    return {ARMED: mark(True), DISARMED: mark(False)}


# имена действий для сторожей объявлений (`ModuleDef.events`): исполнения — `acks(store)` в сборке
ACKS: Final = frozenset({ARMED, DISARMED})

__all__ = ["ACKS", "ARMED", "DISARMED", "EMITS", "ONCE", "SERIES_OF", "STREAK_EVENTS", "acks"]
