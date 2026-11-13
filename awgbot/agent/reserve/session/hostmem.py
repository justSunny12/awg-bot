"""hostmem.py — часть пакета reserve: свободная память хоста для `st` (строка
«памяти N МБ» у второй стороны)."""
from __future__ import annotations


def reserve_mem_free_mb() -> int:
    """Доступная память хоста (MemAvailable), МБ; не прочитать — 0 (без строки)."""
    try:
        with open("/proc/meminfo", encoding="ascii", errors="replace") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0
