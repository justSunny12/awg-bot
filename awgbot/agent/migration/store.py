"""store.py — ключи состояния переезда (`st_migration`): состояние рычага, отметка
«готовность уже доложена», интерфейс, ставший основным на финале, и отметка «ждёт
перезапуска».

Запись — та же, что писал прежний слой базы: то же значение второй раз не пишется и
не коммитится, пустое — пустая строка. Ключи, которые едут гостю (`replica = "in"`
в реестре владения: состояние рычага и отметка готовности), помечают транзакцию
данными, прочие — счётчиками.
"""
from __future__ import annotations

from typing import Final, Iterable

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

    # ── когорта переезда (`migration_cohort`) ────────────────────────────────

    def cohort_put(self, device_ids: Iterable[int | str]) -> None:
        """Когорта целиком — заново (повторное включение рычага не задваивает и не теряет)."""
        with self._db.tx() as cur:
            cur.execute("DELETE FROM migration_cohort")
            cur.executemany("INSERT INTO migration_cohort (device_id) VALUES (?)",
                            [(int(d),) for d in device_ids])

    def cohort(self) -> set[int]:
        """Записи старых устройств когорты (удалённые выпадают каскадом)."""
        return {int(r["device_id"]) for r in
                self._db.conn().execute("SELECT device_id FROM migration_cohort")}

    def cohort_drop(self) -> None:
        with self._db.tx() as cur:
            cur.execute("DELETE FROM migration_cohort")
