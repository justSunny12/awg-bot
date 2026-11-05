"""timeouts.py — потолки времени: наружу и между частями на одном хосте.

Наружу (Telegram, почта, GitHub, DNS-провайдер) — не дольше 10 секунд на
запрос, соединение — 5 секунд с повторами; умолчаний библиотек нет. Сторож —
`tests/unit/test_outbound_timeouts.py`.

Между частями (локальный сокет) — потолок на вызов по классу работы: чтение,
применение, скрипт. Клиент называет его в запросе и дольше ответа не ждёт
(отказ `timeout`). Исполнитель начатое не прерывает: действие доводится до
конца, а его исход хранится под ключом идемпотентности — повтор получит его,
а не исполнит второй раз. Работа дольше самого длинного класса вызовом не
делается: исполнитель отвечает номером задания и сообщает об исходе отдельно.
"""
from __future__ import annotations

from typing import Final

OUT_CONNECT: Final[float] = 5.0        # с — соединение наружу
OUT_TOTAL: Final[float] = 10.0         # с — запрос наружу целиком

LOCAL_CONNECT: Final[float] = 2.0      # с — соединение с сокетом соседа
LOCAL_HELLO: Final[float] = 3.0        # с — привет: версия и отпечаток поставки
LOCAL_WRITE: Final[float] = 10.0       # с — запись одного сообщения в сокет: сосед не читает — соединение закрыто
LOCAL_READ: Final[float] = 5.0         # с — чтение
LOCAL_APPLY: Final[float] = 60.0       # с — применение состояния
LOCAL_SCRIPT: Final[float] = 120.0     # с — работа скрипта
LOCAL_QUEUE: Final[float] = 1.0        # с — ожидание места в доле потоков исполнителя; дольше — отказ «занято»
LOCAL_NOTICE: Final[float] = 10.0      # с — то же для извещения: оно ждёт своей очереди, а не отбрасывается
LOCAL_CALL: Final[float] = LOCAL_READ          # вызов, если клиент не назвал свой потолок
LOCAL_CALL_MAX: Final[float] = LOCAL_SCRIPT    # самый длинный вызов; дольше — заданием


# класс времени операции → потолок, мс; класс объявляет операция (`@read`, `@act(time="script")`)
CLASS_MS: Final[dict[str, int]] = {"read": int(LOCAL_READ * 1000), "apply": int(LOCAL_APPLY * 1000),
                                   "script": int(LOCAL_SCRIPT * 1000)}


def call_ms(dl_ms: int | None) -> int:
    """Потолок вызова в миллисекундах: названный клиентом, но в пределах общего."""
    ceiling = int(LOCAL_CALL_MAX * 1000)
    if dl_ms is None:
        return int(LOCAL_CALL * 1000)
    return max(1, min(int(dl_ms), ceiling))
