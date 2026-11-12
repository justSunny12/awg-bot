"""store.py — ключи состояния своей установки (`st_updates`): цель и отметка
уведомления, сохранённый список выпусков и кэш метаданных, отметка похода,
отметка ожидания установки, заглушка уведомлений, окна в чате, обещание
перезапуска, digest установки.

Запись — та же, что писал прежний слой базы: то же значение второй раз не пишется
и не коммитится, пустое — пустая строка; ключи своей установки в реплику не едут,
поэтому транзакция помечается счётчиками (кроме ключей, которые реестр владения
отдаёт гостю). Чтение JSON — как у прежнего слоя: пусто, мусор или не тот вид
(словарь, список) — пустой того же вида, каждый раз новый.

`get_state` / `set_state` — те же операции под именами состояния «ключ → строка»:
метки установки (`marks.py`) пишут digest через них, кто бы ни отдал им базу.
"""
from __future__ import annotations

import json
from typing import Any, Final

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

    def put(self, key: str, value: str) -> bool:
        """Записать ключ; то же значение не пишется. Возвращает, была ли запись."""
        was = state.get(self._db.conn(), key)
        if was is not None and was == value:
            return False
        with self._db.tx() as cur:
            state.put(cur, key, value)
            self._kernel.note(DATA if _replicated(key) else COUNTERS)    # отметка — после записи
        return True

    def _json(self, key: str) -> Any:
        try:
            return json.loads(self.get(key) or "null")
        except json.JSONDecodeError:
            return None

    def get_dict(self, key: str) -> dict[str, Any]:
        data = self._json(key)
        return data if isinstance(data, dict) else {}

    def get_list(self, key: str) -> list[Any]:
        data = self._json(key)
        return data if isinstance(data, list) else []

    def get_state(self, key: str) -> str | None:
        return self.get(key)

    def set_state(self, key: str, value: str) -> bool:
        return self.put(key, value)
