"""store.py — ключи состояния копий (`st_backups`): секрет шифрования, копия по
событию и её файл, ожидание шлюзов после восстановления, месяц последней
месячной копии и месяц сказанного «копия не снята без фразы».

Запись — та же, что писал прежний слой базы: то же значение второй раз не пишется
и не коммитится, пустое — пустая строка, JSON читается с тем же терпением к
мусору. Ключи, которые едут гостю (`replica = "in"` в реестре владения), помечают
транзакцию данными, прочие — счётчиками.
"""
from __future__ import annotations

import json
from typing import Any, ContextManager, Final

from awgbot.agent.kernel import state, storebase
from awgbot.agent.kernel.db import COUNTERS, DATA, Kernel
from awgbot.proto import owners

_replica: frozenset[str] | None = None


def _replicated(key: str) -> bool:
    global _replica
    if _replica is None:
        _replica = frozenset(owners.load().state_forms(replica="in"))
    return key in _replica


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)
        self._kernel: Final = kernel

    def get(self, key: str) -> str | None:
        return state.get(self._db.conn(), key)

    def get_json(self, key: str, default: dict[str, Any]) -> dict[str, Any]:
        """Ключ как JSON-объект; пусто, мусор или другой тип — копия `default`."""
        try:
            data = json.loads(self.get(key) or "null")
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            return data
        return dict(default)

    def put(self, key: str, value: str) -> bool:
        """Записать ключ; то же значение не пишется. Возвращает, была ли запись."""
        was = state.get(self._db.conn(), key)
        if was is not None and was == value:
            return False
        with self._db.tx() as cur:
            state.put(cur, key, value)
            self._kernel.note(DATA if _replicated(key) else COUNTERS)    # отметка — после записи
        return True

    def tx(self, *, immediate: bool = False) -> ContextManager[object]:
        """Транзакция ядра: «прочитал — решил — записал» под замком записи."""
        return self._db.tx(immediate=immediate)
