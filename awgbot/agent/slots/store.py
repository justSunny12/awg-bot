"""store.py — хранилище модуля slots: строки слотов шлюзов (`gateways`).

Порядок везде один: предпочтительный первым, затем по номеру слота. Он же решает
споры — кандидат на переключение, одна подсеть у двух слотов. Предпочтительный
слот один: снять отметку со всех и поставить одному — одной транзакцией
вызывающего, частичный уникальный индекс не даст двух даже на миг.

Запросы — те, что прежде вёл слой базы (`awgbot/infra/db`), тем же текстом; записи
зовутся в его транзакции. Ключи состояния слотов — у хранилищ подмодулей
(`link/`, `chan/`, `join/`).
"""
from __future__ import annotations

import sqlite3
from typing import Final, Mapping

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import Kernel

_ORDER: Final = " ORDER BY preferred DESC, id"

Row = sqlite3.Row


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)

    def _q(self, sql: str, args: tuple[object, ...] = ()) -> sqlite3.Cursor:
        return self._db.conn().execute(sql, args)

    # ── чтение ───────────────────────────────────────────────────────────────

    def all(self) -> list[Row]:
        return self._q("SELECT * FROM gateways" + _ORDER).fetchall()

    def get(self, slot: int) -> Row | None:
        row: Row | None = self._q("SELECT * FROM gateways WHERE id = ?", (slot,)).fetchone()
        return row

    def of_device(self, device: int) -> Row | None:
        """Слот устройства; в окне переезда двойник находит слот по оригиналу пары."""
        row: Row | None = self._q(
            "SELECT g.* FROM gateways g JOIN devices d ON d.id = ? "
            "WHERE g.device_id = d.id OR (d.twin_of IS NOT NULL AND g.device_id = d.twin_of)",
            (device,)).fetchone()
        return row

    def next_id(self) -> int:
        """Следующий свободный номер слота."""
        row = self._q("SELECT COALESCE(MAX(id), 0) + 1 AS n FROM gateways").fetchone()
        return int(row["n"])

    def empty(self) -> bool:
        return bool(self._q("SELECT COUNT(*) AS n FROM gateways").fetchone()["n"] == 0)

    # ── запись (в транзакции вызывающего) ────────────────────────────────────

    def preferred_clear(self) -> None:
        self._q("UPDATE gateways SET preferred = 0 WHERE preferred = 1")

    def preferred_put(self, slot: int) -> None:
        self._q("UPDATE gateways SET preferred = 1 WHERE id = ?", (slot,))

    def insert(self, slot: int, device: int, link_if: str, link_port: int, link_cidr: str, preferred: bool,
               at: str) -> None:
        self._q(
            "INSERT INTO gateways(id, device_id, link_if, link_port, link_cidr, preferred, "
            "lan_subnets, label, created_at) VALUES (?, ?, ?, ?, ?, ?, '', '', ?)",
            (slot, device, link_if, link_port, link_cidr, 1 if preferred else 0, at))

    def put(self, slot: int, fields: Mapping[str, object]) -> None:
        """Точечная правка колонок слота (имена проверяет вызывающий)."""
        sets = ", ".join(f"{k} = ?" for k in fields)
        self._q(f"UPDATE gateways SET {sets} WHERE id = ?", (*fields.values(), slot))

    def delete(self, slot: int) -> None:
        self._q("DELETE FROM gateways WHERE id = ?", (slot,))
