"""store.py — хранилище модуля routing: личные списки адресов профилей и ключи состояния.

Таблица `client_routing_domains` — строка на (профиль, домен), дедуп даёт
первичный ключ, порядок — по времени добавления. Время добавления называет
вызывающий (строка хранения), как прежде его называл слой базы.

Ключи состояния — прежние (`st_routing` и живость слотов `routing_gw_N_*`, их
начало имени у маршрутизации, снимаются они со слотом): то же значение второй
раз не пишется и не коммитится, пустое — пустая строка. Ключи, которые едут
гостю (`replica = "in"` в реестре владения), помечают транзакцию данными, прочие
— счётчиками: так же, как писал их слой базы.
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final

from awgbot.agent.kernel import state, storebase
from awgbot.agent.kernel.db import COUNTERS, DATA, Kernel
from awgbot.proto import owners


def _data_keys() -> frozenset[str]:
    return frozenset(owners.load().state_forms(replica="in"))


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)
        self._kernel: Final = kernel

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate)

    # ── ключи состояния ──────────────────────────────────────────────────────

    def get_state(self, key: str) -> str | None:
        return state.get(self._db.conn(), key)

    def set_state(self, key: str, value: str) -> bool:
        """Записать ключ; то же значение — не пишется и не коммитится. Ответ — была ли запись."""
        was = state.get(self._db.conn(), key)
        if was is not None and was == value:
            return False
        with self._db.tx() as cur:
            state.put(cur, key, value)
            self._kernel.note(DATA if key in _data_keys() else COUNTERS)   # отметка — после записи
        return True

    # ── личные списки ────────────────────────────────────────────────────────

    def move(self, source: int, target: int) -> None:
        """Список — с профиля на профиль; дубли у получателя не задваиваются (PK (client_id, domain))."""
        with self._db.tx() as cur:
            cur.execute("INSERT OR IGNORE INTO client_routing_domains (client_id, domain, added_at) "
                        "SELECT ?, domain, added_at FROM client_routing_domains WHERE client_id = ?",
                        (target, source))
            cur.execute("DELETE FROM client_routing_domains WHERE client_id = ?", (source,))

    def domains(self, profile: int) -> list[str]:
        """Личный список профиля, в порядке добавления."""
        return [r["domain"] for r in self._db.conn().execute(
            "SELECT domain FROM client_routing_domains WHERE client_id = ? "
            "ORDER BY added_at, domain", (profile,)).fetchall()]

    def add(self, profile: int, domain: str, at: str) -> bool:
        """True — добавлен, False — уже был. Дедуп даёт PK, отдельной проверки
        (с гонкой между SELECT и INSERT) не требуется."""
        with self._db.tx() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO client_routing_domains "
                "(client_id, domain, added_at) VALUES (?, ?, ?)",
                (profile, domain, at))
            return cur.rowcount > 0

    def remove(self, profile: int, domain: str) -> bool:
        """True — удалён, False — такого и не было."""
        with self._db.tx() as cur:
            cur.execute(
                "DELETE FROM client_routing_domains "
                "WHERE client_id = ? AND domain = ?", (profile, domain))
            return cur.rowcount > 0

    def clear(self, profile: int) -> int:
        """Очистить список целиком. Ответ — сколько записей удалено."""
        with self._db.tx() as cur:
            cur.execute("DELETE FROM client_routing_domains WHERE client_id = ?", (profile,))
            return int(cur.rowcount)

    def by_profile(self) -> dict[int, list[str]]:
        """{профиль: [домены]} по всем профилям — для конфига резолвера; без личных доменов — нет в ответе."""
        out: dict[int, list[str]] = {}
        for r in self._db.conn().execute(
                "SELECT client_id, domain FROM client_routing_domains "
                "ORDER BY client_id, added_at, domain").fetchall():
            out.setdefault(int(r["client_id"]), []).append(r["domain"])
        return out
