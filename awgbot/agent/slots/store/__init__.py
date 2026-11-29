"""store — хранилище модуля slots: строки слотов (`rows.py`, таблица — `schema.py`) и ключи состояния
`st_slots` (`state.py`). Транзакции — под именем модуля: коммит слотов будит такты верхних, назвавших `slots` в
`wake` (маршрутизация, файервол, копии, обновления).
"""
from __future__ import annotations

import sqlite3
from typing import Callable, ContextManager, Final

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.wholedb import Ro, Row
from awgbot.agent.slots.store.rows import Rows, SlotRow
from awgbot.agent.slots.store.state import State

MODULE: Final = "slots"


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False, clock: Clock | None = None) -> None:
        self._db: Final = storebase.Store(kernel, module=MODULE)
        self._kernel: Final = kernel
        self.rows: Final = Rows(self._db)
        self.state: Final = State(kernel, owner=MODULE, strict=strict, clock=clock)

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        """Транзакция модуля (вложенная — часть внешней); `immediate` — «прочитал — решил — записал»."""
        return self._db.tx(immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        """Пачка чтений одного ответа — состояние базы на вход."""
        return self._kernel.snapshot()

    def after_rollback(self, fn: Callable[[], None]) -> None:
        """`fn` — если внешняя транзакция потока откатится (в том же потоке, сразу после отката); вне транзакции —
        ничего."""
        self._kernel.after_rollback(fn)

    # ── слияние восстанавливаемой копии: вторая база — только чтением ────────

    @staticmethod
    def other_rows(other: Ro) -> list[Row]:
        """Строки слотов второй базы всеми колонками, по номеру."""
        return other.rows(("gateways",), "SELECT * FROM gateways ORDER BY id")

    @staticmethod
    def other_text(other: Ro, key: str) -> str | None:
        """Значение ключа состояния второй базы; нет — `None`."""
        return next((v for _t, k, v, _at in other.state_items() if k == key), None)


__all__ = ["MODULE", "SlotRow", "Store"]
