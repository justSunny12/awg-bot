"""store.py — хранилище канала конфигурации слотов: ключи состояния `st_slots`.

Ключи — те, что писали прежние сборки (`live.py`: сессия, снимок, ответы шлюза,
документ, свои списки, фиды, порт канала, «SMB в туннеле»); значения — строки
прежнего вида, их читают экраны, копия сервера и прежний слой. Правила записи
прежние: то же значение второй раз не пишется и не коммитится, снятое — пустая
строка (ключ остаётся), запись — счётчик, а не данные установки (пакет второго
сервера на ней не устаревает). JSON читается так же, как читал прежний слой:
пусто, мусор или другой тип — умолчание, отдельной копией на каждый вызов.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, ContextManager, Final, Protocol, TypeVar

from awgbot.agent.kernel import state, storebase
from awgbot.agent.kernel.db import COUNTERS, Kernel

T = TypeVar("T", dict[str, Any], list[Any])


class State(Protocol):
    """Что тела канала берут у хранилища: ключ — строкой, значение — строкой."""

    def get(self, key: str) -> str | None: ...

    def put(self, key: str, value: str) -> bool: ...

    def json(self, key: str, default: T) -> T: ...

    def tx(self) -> ContextManager[object]: ...


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)
        self._kernel: Final = kernel

    def tx(self) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx()

    def get(self, key: str) -> str | None:
        return state.get(self._db.conn(), key)

    def put(self, key: str, value: str) -> bool:
        """Записать; то же значение — не пишется. Ответ — была ли запись."""
        was = state.get(self._db.conn(), key)
        if was is not None and was == value:
            return False
        with self._db.tx() as cur:
            state.put(cur, key, value)
            self._kernel.note(COUNTERS)                  # отметка — после записи
        return True

    def json(self, key: str, default: T) -> T:
        try:
            data = json.loads(self.get(key) or "null")
        except json.JSONDecodeError:
            data = None
        if isinstance(data, type(default)) and not isinstance(data, bool):
            out: T = data
            return out
        return type(default)(default)
