"""rollback.py — часть пакета fleet (см. __init__): откат набора и
«🔁 Повторить» — переходник над модулем набора агента
(`awgbot/agent/updates/fleet/_rollback.py`, там же правила отката).

Ход хранит причину кодом; прежние вызывающие, называющие её словами, — значение
прежнего вида: код по тем же словам (words.py).
"""
from __future__ import annotations

from .order import FleetOut


class FleetRollbackMixin:
    """Откат набора и «🔁 Повторить»."""

    def _fleet_rollback_begin(self, run: dict, out: FleetOut, failed_on, reason) -> FleetOut:
        from .server import _code
        return self.agent.fleet.rollback_begin(run, out, failed_on, _code(reason, failed_on == "main"))

    def _fleet_backward(self, run: dict, out: FleetOut) -> FleetOut:
        return self.agent.fleet.backward(run, out)

    def fleet_gw_retry(self, slot_id: int) -> str:
        """«🔁 Повторить» на уведомлении о неудачном догоне одного шлюза: не
        ждать расписания повтора — команда уйдёт ближайшим тактом. Пусто —
        сброшено; «running» — идёт ход; «nothing» — повторять нечего; «fenced» —
        бот лишён кворума (решений не исполняет, кнопка за загородкой бота)."""
        return self.agent.fleet.gw_retry(slot_id)

    def fleet_retry(self) -> str:
        """Набор откатился или откат не прошёл — ход заново с того, что стоит;
        догоны, не прошедшие трижды, — заново. Пусто — начато; иначе причина."""
        return self.agent.fleet.retry()
