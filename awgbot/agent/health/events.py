"""events.py — что выпускает модуль health: перезагрузку хоста, тревоги ресурсов сервера и шлюза.

Действия «после доставки» `health.resource_armed` / `health.resource_disarmed` взводят и снимают
отметку тревоги ресурса (вариант события — сам ресурс). Оба — `Ack.eager`: у установки без своего
канала к администратору (шлюз до /start или с неработающим ботом) подтверждать некому, и тревога, не взведённая выпуском,
выпускалась бы каждым тактом; повтор безвреден.
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.health.model import Resource
from awgbot.agent.health.store import Store
from awgbot.agent.kernel.events import Ack, Row
from awgbot.proto.events import (evt_health_gateway_load_high, evt_health_gateway_load_recovered,
                                 evt_health_host_rebooted, evt_health_resource_high, evt_health_resource_recovered)

EMITS: Final = (evt_health_gateway_load_high, evt_health_gateway_load_recovered, evt_health_host_rebooted,
                evt_health_resource_high, evt_health_resource_recovered)
ARMED: Final = "health.resource_armed"
DISARMED: Final = "health.resource_disarmed"
ONCE: Final[frozenset[str]] = frozenset()
_RESOURCES: Final[Mapping[str, Resource]] = {"cpu": "cpu", "ram": "ram", "disk": "disk"}


def acks(store: Store) -> Mapping[str, Ack]:
    """Действия «после доставки» над хранилищем модуля."""
    def mark(on: bool) -> Ack:
        def run(row: Row) -> None:
            resource = _RESOURCES.get(row.variant)
            if resource is not None:
                store.armed_put(resource, on)
        return Ack(run, eager=True)
    return {ARMED: mark(True), DISARMED: mark(False)}


# имена действий для сторожей объявлений (`ModuleDef.events`): исполнения — `acks(store)` в сборке
ACKS: Final = frozenset({ARMED, DISARMED})

__all__ = ["ACKS", "ARMED", "DISARMED", "EMITS", "ONCE", "acks"]
