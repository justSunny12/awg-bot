"""events.py — что выпускает модуль slots (слова — у бота): перечни для всего модуля, всех его частей.

Выпускает часть, чьё это действие, в своей транзакции через общий выпуск модуля (`Ctx.events`); адресат —
администратор; поле `slot` — ссылка вида `slot` (`_slot.ref`). Основа сама событий не выпускает: снятие слота
только снимает ждущие события о нём (нити ожиданий на шлюзе, непрочитанного и «шлюз молчит»). Действий «после доставки» нет;
отметки «один раз»: «у интерфейса сервера I1 нет» (`slots.i1_none_told`) и «шлюз молчит» на эпизод
(`slots.silent_told`, ключ слота `gwlink_silent_N`).
"""
from __future__ import annotations

from typing import Final

EMITS: Final = frozenset({
    "evt_gateway_config_drift", "evt_gateway_config_drift_cleared", "evt_gateway_heard",
    "evt_gateway_installed", "evt_gateway_join_failed", "evt_gateway_join_progress", "evt_gateway_line_back",
    "evt_gateway_line_other", "evt_gateway_link_i1_missing", "evt_gateway_link_port_changed_outside",
    "evt_gateway_notices_unread", "evt_gateway_rekey_done", "evt_gateway_rekey_expired",
    "evt_gateway_rekey_failed", "evt_gateway_silent", "evt_gateway_token_apply_failed",
    "evt_gateway_uplink_unreverted",
})
ACKS: Final = frozenset[str]()
ONCE: Final = frozenset({"slots.i1_none_told", "slots.silent_told"})

__all__ = ["ACKS", "EMITS", "ONCE"]
