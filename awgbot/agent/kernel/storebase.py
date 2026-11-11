"""storebase.py — договор хранилища модуля.

Хранилище модуля — файл `store.py` модуля с классом `Store`: конструктор берёт
ядро, методы — запросы по таблицам, которыми модуль владеет по реестру
владения (чужую таблицу читает только названный в `reads`, пишет — никто).
Здесь — основание такого класса: держит ядро и отдаёт транзакцию и
соединение. Логики в нём нет и появляться не должно: запросы — у модуля.

Хранилище модуля берёт основание композицией, не наследованием:

    class Store:
        def __init__(self, kernel: Kernel) -> None:
            self._db = storebase.Store(kernel)

        def get(self, id: int) -> Row | None:
            return self._db.conn().execute("SELECT … FROM своя_таблица WHERE id = ?", (id,)).fetchone()
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final

from .db import Kernel


class Store:
    """Ядро глазами хранилища: транзакция и соединение потока."""

    def __init__(self, kernel: Kernel) -> None:
        self._kernel: Final = kernel

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        """Транзакция ядра (вложенная — часть внешней); `immediate` — замок
        записи с первой строки, для «прочитал — решил — записал»."""
        return self._kernel.tx(immediate=immediate)

    def conn(self) -> sqlite3.Connection:
        """Соединение потока: внутри транзакции — её соединение."""
        return self._kernel.conn()
