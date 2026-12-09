"""events.py — что выпускает модуль slots (слова — у бота): перечни для всего модуля, всех его частей.

Выпускает часть, чьё это действие, в своей транзакции через общий выпуск модуля (`Ctx.events`); адресат —
администратор; поле `slot` — ссылка вида `slot` (`_slot.ref`). Основа сама событий не выпускает: снятие слота
только снимает ждущие события о нём (нити ожиданий на шлюзе и непрочитанного). Действий «после доставки» нет;
отметка «один раз» — одна: «у интерфейса сервера I1 нет» (`slots.i1_none_told`).
"""
from __future__ import annotations

from typing import Final

EMITS: Final = frozenset({
    "evt_gateway_answer_awaited", "evt_gateway_config_drift", "evt_gateway_config_drift_cleared",
    "evt_gateway_installed", "evt_gateway_join_failed", "evt_gateway_join_progress", "evt_gateway_line_back",
    "evt_gateway_line_other", "evt_gateway_link_i1_missing", "evt_gateway_link_port_changed_outside",
    "evt_gateway_notices_unread", "evt_gateway_rekey_declined", "evt_gateway_rekey_done", "evt_gateway_rekey_expired",
    "evt_gateway_rekey_failed", "evt_gateway_token_apply_failed", "evt_gateway_uplink_declined",
    "evt_gateway_uplink_unreverted",
})
ACKS: Final = frozenset[str]()
ONCE: Final = frozenset({"slots.i1_none_told"})

__all__ = ["ACKS", "EMITS", "ONCE"]
