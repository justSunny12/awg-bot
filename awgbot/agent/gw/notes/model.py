"""model.py — постоянные части канала `gw.notes`: уведомления шлюза администратору едут серверу (правило — `part.py`).
"""
from __future__ import annotations

from typing import Final

NAME: Final = "gw.notes"                         # имя части канала (журнал, отказ сборки)
WINDOW: Final = 16                               # уведомлений без ответа сервера — не больше
HOLD_S: Final = 600                              # «у сервера полно» — повтор не раньше (если не ответил `ok` раньше)
HOLD_JITTER: Final = 0.2                         # ... со сдвигом ±20 %: шлюзы одного сервера не стучат разом
WAIT_S: Final = 25                               # долгое ожидание новых строк очереди — не дольше
FAIL_PAUSE_S: Final = 30                         # ожидание новых строк отказало — пауза перед следующим

__all__ = ["FAIL_PAUSE_S", "HOLD_JITTER", "HOLD_S", "NAME", "WAIT_S", "WINDOW"]
