"""notice.py — подписи кнопок под уведомлениями о событиях агента.

Кнопки рисует бот по действиям строки очереди (`actions` каталога): здесь только их слова, теми же словами,
что у кнопок уведомлений выпущенного бота, — вычитка и сторожа терминов видят их в одном месте. Чьи кнопки:

- подписка и продление (`evt_subscription_*`, `evt_traffic_limit_changed`, `evt_profile_terms_changed`) —
  «💳 Подписка», «⏱ Продлить», у предложения отсрочки — «⏱ Отсрочка +N дн.»;
- устройство, добавленное администратором (`evt_device_added`), — ряд выдачи и «❓ Как подключить» (слова
  главной пользователя, `render/panel/client`);
- чужой пир в карантине (`evt_interface_foreign_peer_found`) — «📦 Без владельца»;
- шлюз, не вернувшийся вслед за сервером, и откат хода набора обновлений — «🔁 Повторить»;
- частный DNS (`evt_dns_private_offered`) — три решения;
- новая версия (`evt_softwareUpdate_available`) — «⬆️ Обновить», «🔕 Не уведомлять»; итоги обновления —
  «⬅️ В меню» (`render/chat.TO_MENU`);
- замечания при запуске (`evt_health_startup_remarks`) — «🔕 Больше не показывать»;
- переезд (`evt_migration_needed`) — «🚚 Подготовить переезд», «🚚 Начать переезд».

«Скрыть» — общая подпись каркаса (`render/chat.HIDE`).
"""
from __future__ import annotations

from typing import Final

SUBSCRIPTION: Final = "💳 Подписка"
EXTEND: Final = "⏱ Продлить"
UNASSIGNED: Final = "📦 Без владельца"
RETRY: Final = "🔁 Повторить"
DNS_NOW: Final = "🚚 Переехать сейчас"
DNS_LATER: Final = "📥 При переезде"
DNS_NEVER: Final = "☑️ Не нужно"
UPDATE: Final = "⬆️ Обновить"
UPDATE_ALL: Final = "⬆️ Обновить все хосты"
MUTE: Final = "🔕 Не уведомлять"
REMARKS_MUTE: Final = "🔕 Больше не показывать"
REMARKS_MUTED: Final = "Больше не покажу, пока не исправишь"
REMARKS_CHANGED: Final = "Замечания с тех пор сменились"
MIGRATION_PREPARE: Final = "🚚 Подготовить переезд"
MIGRATION_START: Final = "🚚 Начать переезд"


def grace(days: int) -> str:
    """Кнопка отсрочки с числом дней из события."""
    return f"⏱ Отсрочка +{int(days)} дн."


__all__ = ["DNS_LATER", "DNS_NEVER", "DNS_NOW", "EXTEND", "MIGRATION_PREPARE",
           "MIGRATION_START", "MUTE", "REMARKS_CHANGED", "REMARKS_MUTE", "REMARKS_MUTED", "RETRY", "SUBSCRIPTION", "UNASSIGNED", "UPDATE", "UPDATE_ALL",
           "grace"]
