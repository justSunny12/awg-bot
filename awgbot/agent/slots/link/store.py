"""store.py — ключи состояния слотов сервера (линк, смена ключей, адреса в туннеле,
бот шлюза) и те ключи маршрутизации, которые слоты читают и пишут сами (активный
слот, ручное удержание, отметка переключения, живость слота).

Запись — та же, что писали прежние миксины через слой базы: то же значение второй
раз не пишется и не коммитится; запись ключа, который едет в реплику, — данные,
прочих — счётчик. Имя ключа слота — «<имя>_<слот>» или шаблон с номером внутри.
"""
from __future__ import annotations

import json
from typing import Any, ContextManager, Final

from awgbot.agent.kernel import state, storebase
from awgbot.agent.kernel.db import COUNTERS, DATA, Kernel
from awgbot.proto import owners


def slot_key(name: str, slot: int | str) -> str:
    """Ключ состояния слота: «<имя>_<слот>» или шаблон с номером внутри."""
    return name.format(int(slot)) if "{}" in name else f"{name}_{int(slot)}"


_replica: tuple[str, ...] | None = None


def _replicated(key: str) -> bool:
    """Ключ едет в реплику (пометка ключа в реестре владения)."""
    global _replica
    if _replica is None:
        _replica = tuple(owners.load().state_forms(replica="in"))
    return key in _replica


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)
        self._kernel: Final = kernel

    def tx(self) -> ContextManager[Any]:
        """Одна транзакция на несколько записей (вложенная — часть внешней)."""
        return self._db.tx()

    def get(self, key: str) -> str | None:
        return state.get(self._db.conn(), key)

    def get_json(self, key: str, default: Any) -> Any:
        """Ключ как JSON того же типа, что `default` (словарь или список); пусто, мусор
        или другой тип — копия `default`."""
        try:
            data = json.loads(self.get(key) or "null")
        except json.JSONDecodeError:
            data = None
        if isinstance(data, type(default)) and not isinstance(data, bool):
            return data
        return type(default)(default)

    def put(self, key: str, value: str) -> bool:
        """Записать ключ; то же значение не пишется. Возвращает, была ли запись."""
        was = state.get(self._db.conn(), key)
        if was is not None and was == value:
            return False
        with self._db.tx() as cur:
            state.put(cur, key, value)
            self._kernel.note(DATA if _replicated(key) else COUNTERS)    # отметка — после записи
        return True
