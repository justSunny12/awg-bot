"""unitup.py — сколько секунд юнит systemd в состоянии «active», по `ActiveEnterTimestampMonotonic`.

systemd пишет это свойство в микросекундах монотонных часов ядра (CLOCK_MONOTONIC) от загрузки — тех же, что
`time.monotonic()` на Linux: разность с ними не зависит от перевода настенных часов и от NTP.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Seconds

PROP: Final = "ActiveEnterTimestampMonotonic"


def up_s(raw: str, now_s: float) -> Seconds | None:
    """Целые секунды от входа юнита в «active» до `now_s` (монотонные часы хоста, секунды). Свойства нет, не по
    форме, 0 (юнит в «active» не входил) или отметка позже «сейчас» (часы не те) — `None`: «не узнать», не ноль."""
    raw = raw.strip()
    if not (raw.isascii() and raw.isdigit()):
        return None
    at = int(raw)
    if at <= 0:
        return None
    gone = now_s - at / 1_000_000
    if gone < 0:
        return None
    return Seconds(int(gone))


__all__ = ["PROP", "up_s"]
