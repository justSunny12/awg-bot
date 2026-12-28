"""window.py — окно замеров слотов в памяти процесса: «недоступен», «молчит всё окно», длительность
недоступности, интервал автомата.

Старые замеры выпадают из окна, и неудачи, размазанные дольше окна, поводом не становятся; переключение —
на N-м неуспешном, не дожидаясь заполнения окна. Слот в замене устройства (сопряжение) недоступен всегда, не
меряется и истории не ведёт: замер и серия принадлежат установке на том конце линка, а она при замене другая —
номер и строка слота те же, и ничем, кроме признака замены, прежнюю установку от новой не отличить.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from awgbot.agent.routing._core import Core, SlotMem
from awgbot.agent.routing.store import SWITCHED
from awgbot.agent.slots.model import Slot


@dataclass(frozen=True)
class Cand:
    """Слот выбора: слот шлюза своей линии. `mark` — бит метки его таблицы (путь зонда через его линк); `born` —
    момент заведения строки слота (поколение номера)."""
    slot: int
    link: str
    replacing: bool
    name: str
    born: str

    @property
    def mark(self) -> int:
        return 1 << int(self.slot)


def claim(c: Core, rows: list[Slot]) -> None:
    """Записи памяти — по составу такта: номера нет или строка слота другого поколения — запись прочь; слоту без
    записи — чистая. По всем строкам, не только пригодным: слот, ушедший на чужую линию и вернувшийся, окно
    сохраняет. Единственное место, где записи заводятся и убираются."""
    born = {int(s.id): str(s.created_at) for s in rows}
    for n in [n for n, m in c.mem.slots.items() if born.get(n) != m.born]:
        del c.mem.slots[n]
    for n, b in born.items():
        c.mem.slots.setdefault(n, SlotMem(born=b))


def rec(c: Core, cand: Cand) -> SlotMem | None:
    """Запись кандидата; нет её или она другого поколения — `None` (читающим — «пусто»)."""
    m = c.mem.slots.get(cand.slot)
    return m if m is not None and m.born == cand.born else None


def push(c: Core, cand: Cand, good: bool) -> None:
    m = rec(c, cand)
    if m is not None:
        m.window = (m.window + [good])[-c.window_size():]


def reset(c: Core, slot: int | None = None) -> None:
    # обход — по копии: такт в другом потоке заводит и убирает записи (`claim`), пока рука сбрасывает окна
    if slot is not None:
        m = c.mem.slots.get(slot)
        if m is not None:
            m.window = []
        return
    for m in list(c.mem.slots.values()):
        m.window = []


def of(c: Core, cand: Cand) -> list[bool]:
    m = rec(c, cand)
    return [] if m is None else m.window


def fail_need(c: Core) -> int:
    """Сколько неуспешных замеров в окне делают слот недоступным: N × (100 − порог) / 100, вверх."""
    return max(1, math.ceil(c.window_size() * (100 - c.min_avail()) / 100))


def unavailable(c: Core, cand: Cand) -> bool:
    if cand.replacing:
        return True
    return sum(1 for g in of(c, cand) if not g) >= fail_need(c)


def dead(c: Core, cand: Cand) -> bool:
    """Молчит всё окно: окно заполнено, все замеры неуспешные."""
    win = of(c, cand)
    return len(win) >= c.window_size() and not any(win)


def bad_ticks(c: Core, cand: Cand) -> int:
    """Сколько тактов длится недоступность — от первой неудачи в окне; 0 — доступен."""
    if not unavailable(c, cand):
        return 0
    win = of(c, cand)
    first = next((i for i, g in enumerate(win) if not g), 0)
    return len(win) - first


def interval_ok(c: Core) -> bool:
    """С прошлого автоматического переключения прошёл наименьший интервал автомата. Момент из будущего (часы сервера
    перевели назад) ничего не запрещает: ждать, пока часы его догонят, можно и год."""
    raw = c.store.get(SWITCHED)
    if not raw:
        return True
    try:
        since = c.elapsed(raw)
    except ValueError:
        return True
    return not 0 <= since < 60 * c.min_interval()


__all__ = ["Cand", "bad_ticks", "claim", "dead", "fail_need", "interval_ok", "of", "push", "rec", "reset",
           "unavailable"]
