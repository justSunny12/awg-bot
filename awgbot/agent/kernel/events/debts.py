"""debts.py — долги действий очереди: исполнение действия по исходу строки и память процесса о повторах.

Долг строки (`owed`) живёт в базе, здесь — только память процесса о его повторах. Действие долга часто идёт к
службе хоста под замком записи: при лежащей службе повтор каждым тактом писем брал бы замок раз за разом. Поэтому
после отказа повтора строка пропускает 1, 2, 4, 8 … тактов, но ждёт не дольше `CAP` от отказа; перезапуск процесса
начинает отсчёт заново — долг в базе остался, и первый такт новой жизни его повторит. Строка журнала об отказе
действия — раз на строку за жизнь процесса, пока долг не закрыт.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Final

from ..errors import KernelError
from . import Ack, Row

CAP: Final = timedelta(minutes=15)
_POW_MAX: Final = 16                    # дальше отступ в тактах всё равно упирается в CAP


class Debts:
    def __init__(self) -> None:
        self._told: set[int] = set()
        self._wait: dict[int, tuple[int, int, datetime]] = {}   # строка → (отказов подряд, тактов ждать, момент)

    def tell(self, seq: int) -> bool:
        """Действие строки отказало; ответ — первый ли раз за жизнь процесса (строка журнала — только тогда)."""
        if seq in self._told:
            return False
        self._told.add(seq)
        return True

    def due(self, seq: int, now: datetime) -> bool:
        """Повторять ли долг строки этим тактом; пропущенный такт съедает один такт отступа."""
        got = self._wait.get(seq)
        if got is None:
            return True
        fails, skip, at = got
        if skip <= 0 or now - at >= CAP:
            return True
        self._wait[seq] = (fails, skip - 1, at)
        return False

    def failed(self, seq: int, now: datetime) -> bool:
        """Повтор долга отказал: следующий — через вдвое больше тактов. Ответ — как у `tell`."""
        fails = self._wait[seq][0] + 1 if seq in self._wait else 1
        self._wait[seq] = (fails, 2 ** min(fails - 1, _POW_MAX) - 1, now)
        return self.tell(seq)

    def closed(self, seq: int) -> None:
        """Долг закрыт: строке больше нечего помнить."""
        self._told.discard(seq)
        self._wait.pop(seq, None)


class ActionFailed(Exception):
    """Действие «после исхода» отказало; причина — `__cause__`. Исход строки остаётся, действие — долгом."""


def run(ack: Ack | None, row: Row) -> None:
    """Действие по исходу строки; отказ ядра — как есть, отказ самого действия — `ActionFailed`."""
    if ack is None:
        return
    try:
        ack.run(row)
    except KernelError:
        raise                                     # отказ ядра (сторож записи) — хуку диспетчера, не строке
    except Exception as e:                        # noqa: BLE001 — отказ действия становится долгом строки
        raise ActionFailed() from e


__all__ = ["CAP", "ActionFailed", "Debts", "run"]
