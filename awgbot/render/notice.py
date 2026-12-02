"""notice.py — подписи кнопок под уведомлениями о событиях агента.

Кнопки рисует бот по действиям строки очереди (`actions` каталога): здесь только их слова, теми же словами,
что у кнопок уведомлений выпущенного бота, — вычитка и сторожа терминов видят их в одном месте. Чьи кнопки:

- подписка и продление (`evt_subscription_*`, `evt_traffic_limit_changed`, `evt_profile_terms_changed`) —
  «💳 Подписка», «⏱ Продлить», у предложения отсрочки — «⏱ Отсрочка +N дн.»;
- устройство, добавленное администратором (`evt_device_added`), — ряд выдачи и «❓ Как подключить» (слова
  главной пользователя, `render/panel/client`);
- чужой пир в карантине (`evt_interface_foreign_peer_found`) — «📦 Без профиля»;
- догон шлюза и откат хода набора обновлений — «🔁 Повторить»;
- вопрос шлюза (`evt_gateway_question_pending`) — «⏳ Решить»;
- частный DNS (`evt_dns_private_offered`) — три решения;
- новая версия (`evt_softwareUpdate_available`) — «⬆️ Обновить», «🔕 Не уведомлять»; итоги обновления —
  «⬅️ В меню» (`render/chat.TO_MENU`);
- копия, пришедшая через шлюз (`evt_backup_copy_relayed`), — «⬅️ Отмена» (`render/chat.CONFIRM_CANCEL`) и
  «♻️ Восстановить»;
- переезд (`evt_migration_needed`) — «🚚 Подготовить переезд», «🚚 Начать переезд»;
- отчёт о восстановлении (`evt_backup_restore_done`) — «📋 Весь список» не вставших устройств.

«Скрыть» — общая подпись каркаса (`render/chat.HIDE`).
"""
from __future__ import annotations

from typing import Final

SUBSCRIPTION: Final = "💳 Подписка"
EXTEND: Final = "⏱ Продлить"
UNASSIGNED: Final = "📦 Без профиля"
RETRY: Final = "🔁 Повторить"
ANSWER: Final = "⏳ Решить"
DNS_NOW: Final = "🚚 Переехать сейчас"
DNS_LATER: Final = "📥 При переезде"
DNS_NEVER: Final = "☑️ Не нужно"
UPDATE: Final = "⬆️ Обновить"
MUTE: Final = "🔕 Не уведомлять"
RESTORE: Final = "♻️ Восстановить"
MIGRATION_PREPARE: Final = "🚚 Подготовить переезд"
MIGRATION_START: Final = "🚚 Начать переезд"
LOST_ROWS: Final = "📋 Весь список"


def grace(days: int) -> str:
    """Кнопка отсрочки с числом дней из события."""
    return f"⏱ Отсрочка +{int(days)} дн."


__all__ = ["ANSWER", "DNS_LATER", "DNS_NEVER", "DNS_NOW", "EXTEND", "LOST_ROWS", "MIGRATION_PREPARE",
           "MIGRATION_START", "MUTE", "RESTORE", "RETRY", "SUBSCRIPTION", "UNASSIGNED", "UPDATE", "grace"]
