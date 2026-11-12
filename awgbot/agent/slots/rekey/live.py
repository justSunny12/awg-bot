"""live.py — смена ключей линка: сроки и замок переходов (один на модуль и прежние места)."""
from __future__ import annotations

import threading
from typing import Final

ASK_HOURS: Final = 24          # без решения человека дольше — переход снимается
SWITCH_SECONDS: Final = 180    # после link_go — ждём hello новым ключом столько, иначе прежние
DECLINED_HOURS: Final = 24     # отказ шлюза держится строкой карточки столько

# Переходы слота (commit по таймеру, отказ шлюза, срок, старт) зовутся из
# разных потоков: скрипт линка не должен идти двумя режимами сразу.
_REKEY_LOCK: Final = threading.RLock()
