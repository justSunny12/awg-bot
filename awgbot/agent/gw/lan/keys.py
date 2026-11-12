"""keys.py — ключи состояния VPN-транзита шлюза: те же, что писали прежние сборки
(литералами: их видит сторож реестра владения)."""
from __future__ import annotations

from typing import Final

_LAN_LAST_KEY: Final = "gw_lan_counters"       # {"lan": pkts, "dns": pkts, "lan_at": iso, "dns_at": iso}
_LAN_FAILS_KEY: Final = "gw_lan_lists_fails"
_LAN_CHANNEL_HASH_KEY: Final = "gwlink_lists_hash"
_LAN_CHANNEL_AT_KEY: Final = "gwlink_lists_at"
# момент, когда сервер подтвердил: фиды шлюза совпадают с его свежей сверкой
# (lists_ok или повторная доставка тех же); строка «📋 Списки · обн. …» берёт
# позднее из него и времени последней записи списков. Отдельно от запаса
# выше: тот отмечается и при закрытии сессии, а это не сверка
_LAN_CHANNEL_CONFIRMED_KEY: Final = "gwlink_lists_confirmed"
