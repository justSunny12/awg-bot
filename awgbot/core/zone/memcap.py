"""memcap.py — потолки памяти юнитов зоны по памяти хоста: гостя и процесса открытия.

Оба потолка агент считает по размерам базы, пакета и снимка (функции размеров договора,
`zone/model.py`), а снимок (`rep.bin`) лежит на диске гостя — гость пишет его сам. Верх у
обоих один: память хоста без запаса для служб самого резерва (`GUEST_HOST_KEEP_MB`); без
верха снимок прошлого гостя поднимал бы потолок за память хоста. Низ — пол скрипта зоны
(гость) и пол процесса открытия. Потолок, который хост вмещает, не меняется: меньшая доля
(например, половина) урезала бы и честный потолок на малом хосте, прошедшем проверку
готовности, — гостя с большой базой там убивал бы потолок, а не нехватка памяти. Память
хоста не прочитана или потолок не назван (0 — умолчание скрипта) — потолок как назван.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.core.os.host import Host
from awgbot.core.zone.model import GUEST_HOST_KEEP_MB, GUEST_MEM_FLOOR_MB, OPEN_MEM_FLOOR_MB
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.core")

MEMINFO: Final = "/proc/meminfo"                      # память хоста — для верха потолков памяти зоны
MEMINFO_MAX: Final = 64 * 1024


def meminfo_total_mb(text: str) -> int:
    """Память хоста (MemTotal) из текста /proc/meminfo, МБ; не разобрать — 0."""
    for line in text.splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) // 1024
    return 0


def _capped(memory_mb: int, host_mb: int, floor_mb: int) -> int:
    if host_mb <= 0 or memory_mb <= 0:
        return int(memory_mb)
    return min(int(memory_mb), max(floor_mb, int(host_mb) - GUEST_HOST_KEEP_MB))


def guest_memory_cap_mb(memory_mb: int, host_mb: int) -> int:
    """Потолок памяти гостя, урезанный сверху памятью хоста без запаса, не ниже `GUEST_MEM_FLOOR_MB`."""
    return _capped(memory_mb, host_mb, GUEST_MEM_FLOOR_MB)


def open_memory_cap_mb(memory_mb: int, host_mb: int) -> int:
    """Потолок памяти процесса открытия — тем же правилом, не ниже `OPEN_MEM_FLOOR_MB`."""
    return _capped(memory_mb, host_mb, OPEN_MEM_FLOOR_MB)


def host_mb(host: Host) -> int:
    """Память хоста (MemTotal), МБ; не прочитана — 0."""
    try:
        return meminfo_total_mb(host.read(MEMINFO, limit=MEMINFO_MAX).decode("ascii", "replace"))
    except (OSError, ApiError):
        return 0


def guest(host: Host, memory_mb: int) -> int:
    """Потолок памяти гостя — не выше памяти хоста без запаса для его служб (не ниже пола скрипта)."""
    total = host_mb(host)
    capped = guest_memory_cap_mb(int(memory_mb), total)
    if capped != int(memory_mb):
        log.warning("потолок памяти гостя %d МБ урезан до %d МБ — память хоста %d МБ без запаса для его служб",
                    memory_mb, capped, total)
    return capped


def opening(host: Host, memory_mb: int) -> int:
    """Потолок памяти процесса открытия — тем же правилом, с полом процесса открытия."""
    total = host_mb(host)
    capped = open_memory_cap_mb(int(memory_mb), total)
    if capped != int(memory_mb):
        log.warning("потолок памяти процесса открытия %d МБ урезан до %d МБ — память хоста %d МБ без запаса "
                    "для его служб", memory_mb, capped, total)
    return capped
