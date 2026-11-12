"""state.py — часть пакета fleet (см. __init__): ход набора `fleet_target` и
состояние шлюза в наборе `gwupd_<слот>` — переходник над модулем набора агента
(`awgbot/agent/updates/fleet`); форма хода и состояния шлюза описана там.

Константы состояний и `new_id` — те же объекты, что у модуля. Ключ шлюза в
наборе — по реестру слотовых ключей (`gateway_link/slotkeys`): модуль берёт его
портом отсюда.
"""
from __future__ import annotations

from awgbot.agent.updates.fleet._common import (ACTIVE_RUN, DONE, FAILURES, IN_FLIGHT, RELEASE_KEY,  # noqa: F401
                                                ROLLBACK_FAILED, ROLLED_BACK, ROLLING_BACK, RUN_KEY, RUNNING, new_id)

_FLEET_SLOT_KEY = "gwupd"           # слотовый ключ литералом — его видит сторож реестра gateway_link/slotkeys


def slot_key(slot_id: int) -> str:
    """Ключ состояния шлюза в наборе."""
    from awgbot.domain.services.gateway_link import slotkeys     # лениво: пакет сервисов подмешивает fleet
    return slotkeys.key(_FLEET_SLOT_KEY, slot_id)


class FleetStateMixin:
    """Чтение и запись хода и состояний шлюзов."""

    def fleet_run(self) -> dict:
        return self.agent.fleet.run()

    def fleet_run_set(self, run: dict) -> None:
        self.agent.fleet.run_set(run)

    def fleet_slot(self, slot_id: int) -> dict:
        return self.agent.fleet.slot(slot_id)

    def fleet_slot_set(self, slot_id: int, data: dict) -> None:
        self.agent.fleet.slot_set(slot_id, data)

    def fleet_running(self) -> bool:
        return self.agent.fleet.running()
