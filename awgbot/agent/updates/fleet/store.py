"""store.py — ключи состояния набора (`st_updates`): ход `fleet_target`, выпуск
набора `fleet_release` и состояние шлюза в наборе `gwupd_<слот>`.

Запись — та же, что писал прежний слой базы: то же значение второй раз не пишется
и не коммитится, пустое — пустая строка; ключи набора в реплику не едут, поэтому
транзакция помечается счётчиками (кроме ключей, которые реестр владения отдаёт
гостю). Чтение словаря — как у прежнего слоя: пусто, мусор или не словарь — пустой.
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

    def get_dict(self, key: str) -> dict[str, Any]:
        try:
            data = json.loads(self.get(key) or "null")
        except json.JSONDecodeError:
            data = None
        return data if isinstance(data, dict) else {}

    def put_dict(self, key: str, data: dict[str, Any]) -> None:
        self.put(key, json.dumps(data, ensure_ascii=False) if data else "")
