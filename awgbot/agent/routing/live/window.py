"""window.py — окно замеров слотов в памяти процесса: «недоступен», «молчит всё окно», длительность
недоступности, интервал автомата.

Старые замеры выпадают из окна, и неудачи, размазанные дольше окна, поводом не становятся; переключение —
на N-м неуспешном, не дожидаясь заполнения окна. Слот в замене устройства (сопряжение) недоступен всегда.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from awgbot.agent.routing._core import Core
from awgbot.agent.routing.store import SWITCHED


@dataclass(frozen=True)
class Cand:
    """Слот выбора: слот шлюза своей линии либо запасной (порт `Spare`). `mark` — бит метки его таблицы
    (путь зонда через его линк); `via` — шлюз маршрута у линка не «точка-точка»."""
    slot: int
    link: str
    spare: bool
    preferred: bool
    replacing: bool
    via: str | None
    name: str

    @property
    def mark(self) -> int:
        return 1 << int(self.slot)


def push(c: Core, slot: int, good: bool) -> None:
    win = c.mem.windows
    win[slot] = (win.get(slot, []) + [good])[-c.window_size():]


def reset(c: Core, slot: int | None = None) -> None:
    if slot is None:
        c.mem.windows.clear()
    else:
        c.mem.windows.pop(slot, None)


def of(c: Core, slot: int) -> list[bool]:
    return c.mem.windows.get(slot, [])


def fail_need(c: Core) -> int:
    """Сколько неуспешных замеров в окне делают слот недоступным: N × (100 − порог) / 100, вверх."""
    return max(1, math.ceil(c.window_size() * (100 - c.min_avail()) / 100))


def unavailable(c: Core, cand: Cand | None, slot: int | None = None) -> bool:
    if cand is not None and cand.replacing:
        return True
    key = cand.slot if cand is not None else slot
    if key is None:
        return False
    return sum(1 for g in of(c, key) if not g) >= fail_need(c)


def dead(c: Core, slot: int) -> bool:
    """Молчит всё окно: окно заполнено, все замеры неуспешные."""
    win = of(c, slot)
    return len(win) >= c.window_size() and not any(win)


def bad_ticks(c: Core, cand: Cand) -> int:
    """Сколько тактов длится недоступность — от первой неудачи в окне; 0 — доступен."""
    if not unavailable(c, cand):
        return 0
    win = of(c, cand.slot)
    first = next((i for i, g in enumerate(win) if not g), 0)
    return len(win) - first


def interval_ok(c: Core) -> bool:
    """С прошлого автоматического переключения прошёл наименьший интервал автомата."""
    raw = c.store.get(SWITCHED)
    if not raw:
        return True
    try:
        since = c.elapsed(raw)
    except ValueError:
        return True
    return since >= 60 * c.min_interval()


__all__ = ["Cand", "bad_ticks", "dead", "fail_need", "interval_ok", "of", "push", "reset", "unavailable"]
