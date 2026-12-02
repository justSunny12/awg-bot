"""storebase.py — договор хранилища модуля.

Хранилище модуля — файл `store.py` модуля с классом `Store`: конструктор берёт
ядро, методы — запросы по таблицам, которыми модуль владеет по реестру
владения (чужую таблицу читает только названный в `reads`, пишет — никто).
Здесь — основание такого класса: держит ядро и отдаёт транзакцию и
соединение. Логики в нём нет и появляться не должно: запросы — у модуля.

Транзакции хранилища идут под именем его модуля (`module`): ядро отдаёт имя подписчикам
коммита (`Commit.owners`), и такты верхних модулей, назвавшие этот модуль в `wake`, будятся.

Хранилище модуля берёт основание композицией, не наследованием:

    class Store:
        def __init__(self, kernel: Kernel) -> None:
            self._db = storebase.Store(kernel, module="slots")

        def get(self, id: int) -> Row | None:
            return self._db.conn().execute("SELECT … FROM своя_таблица WHERE id = ?", (id,)).fetchone()
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final

from .db import Kernel


class Store:
    """Ядро глазами хранилища: транзакция и соединение потока."""

    def __init__(self, kernel: Kernel, *, module: str = "") -> None:
        """`module` — имя модуля на проводе («slots», «notify.mail»); пусто — оператор всей базы."""
        self._kernel: Final = kernel
        self._module: Final = module

    def tx(self, *, immediate: bool = False, counters: bool | None = None) -> ContextManager[sqlite3.Cursor]:
        """Транзакция ядра под именем модуля (вложенная — часть внешней); `immediate` — замок
        записи с первой строки, для «прочитал — решил — записал»; `counters` — вид изменений под
        рамкой (`Kernel.tx`)."""
        return self._kernel.tx(immediate=immediate, owner=self._module, counters=counters)

    def conn(self) -> sqlite3.Connection:
        """Соединение потока: внутри транзакции — её соединение."""
        return self._kernel.conn()
