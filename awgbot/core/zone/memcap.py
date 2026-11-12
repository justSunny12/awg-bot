"""memcap.py — потолки памяти юнитов зоны по памяти хоста: гостя и процесса открытия.

Оба потолка агент считает по размерам базы, пакета и снимка, а снимок (`rep.bin`)
лежит на диске гостя — гость пишет его сам. Верх у обоих один: память хоста без
запаса для служб самого резерва (правило — `common/rsvsize`); память хоста не
прочитана — потолок как назван.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.common.rsvsize import guest_memory_cap_mb, meminfo_total_mb, open_memory_cap_mb
from awgbot.core.os.host import Host
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.core")

MEMINFO: Final = "/proc/meminfo"                      # память хоста — для верха потолков памяти зоны


def host_mb(host: Host) -> int:
    """Память хоста (MemTotal), МБ; не прочитана — 0."""
    try:
        return meminfo_total_mb(host.read(MEMINFO, limit=64 * 1024).decode("ascii", "replace"))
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
