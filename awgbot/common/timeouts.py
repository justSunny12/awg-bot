"""timeouts.py — потолки времени: наружу и между частями на одном хосте.

Наружу (Telegram, почта, GitHub, DNS-провайдер) — не дольше 10 секунд на
запрос, соединение — 5 секунд с повторами; умолчаний библиотек нет. Сторож —
`tests/unit/test_outbound_timeouts.py`.

Между частями (локальный сокет) — свой потолок на вызов: клиент называет его
в запросе, исполнитель дольше не держит. Длинные действия (обновление, сборка
пакета) называют свой потолок явно, но не выше `LOCAL_CALL_MAX`.
"""
from __future__ import annotations

from typing import Final

OUT_CONNECT: Final[float] = 5.0        # с — соединение наружу
OUT_TOTAL: Final[float] = 10.0         # с — запрос наружу целиком

LOCAL_CONNECT: Final[float] = 2.0      # с — соединение с сокетом соседа
LOCAL_HELLO: Final[float] = 3.0        # с — привет: версия и отпечаток поставки
LOCAL_CALL: Final[float] = 5.0         # с — вызов соседа, если клиент не назвал свой потолок
LOCAL_CALL_MAX: Final[float] = 600.0   # с — самый длинный вызов (обновление, пакет)


def call_ms(dl_ms: int | None) -> int:
    """Потолок вызова в миллисекундах: названный клиентом, но в пределах общего."""
    ceiling = int(LOCAL_CALL_MAX * 1000)
    if dl_ms is None:
        return int(LOCAL_CALL * 1000)
    return max(1, min(int(dl_ms), ceiling))
