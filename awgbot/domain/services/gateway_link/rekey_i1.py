"""rekey_i1.py — I1 живым линкам: автоматическая смена ключей `auto=i1`, когда I1
шлюзовой стороны линка не тот, что у интерфейса AWG сервера.

Тело — у модуля слотов агента (`agent/slots/rekey/_i1.py`); здесь прежние имена.
"""
from __future__ import annotations

from typing import Optional

from awgbot.agent.slots.rekey._i1 import (NONE_TOLD_KEY, RETRY_JITTER, RETRY_S, T_L1, T_L2,  # noqa: F401
                                          TRIES_WARN, WINDOW_S)
from awgbot.domain.services.types import Notification


class RekeyI1Mixin:
    """План смен ключей ради I1 и строки карточки."""

    _I1_KEY = "gwlink_i1"

    def gateway_i1_plan(self, slot_id: int) -> dict:
        return self.agent.rekey.plan(slot_id)

    def _i1_plan_save(self, slot_id: int, plan: dict) -> None:
        self.agent.rekey.plan_save(slot_id, plan)

    def _i1_failed(self, gw, plan: dict, why: str) -> None:
        """Попытка не встала (или не начата) — неудача в счёт, повтор через сутки."""
        self.agent.rekey.i1_failed(gw, plan, why)

    def gateway_i1_tick(self) -> tuple[list[int], list[Notification]]:
        """Такт живости: ([слот, которому начата смена ключей], уведомления)."""
        return self.agent.rekey.i1_tick()

    def gateway_i1_line(self, slot_id: int) -> Optional[str]:
        """Строка карточки слота: «не встало трижды»; иначе None. Без сети."""
        return self.agent.rekey.i1_line(slot_id)
