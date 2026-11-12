"""
rsvsize.py — прежний путь размеров гостевой зоны резерва. Арифметика живёт в
`awgbot/common/rsvsize.py`: её берёт и служба хоста (потолок памяти юнита процесса
открытия) — правило одно у агента, процесса открытия и службы хоста.
"""
from __future__ import annotations

from awgbot.common.rsvsize import (  # noqa: F401 — имена прежнего пути
    DB_SIZE_CEIL, GUEST_MEM_FLOOR_MB, GUEST_PROC_MB, OPEN_MEM_FLOOR_MB, PKG_MEM_WARN_BYTES, STORE_CEIL_MB,
    STORE_FLOOR_MB, db_size_of, guest_memory_mb, guest_need_mb, mb_up, open_memory_mb, store_mb)
