"""store.py — хранилище модуля devices: записи устройств и их истории.

Строка устройства здесь — только таблица `devices`; строка его счётчиков
(`device_traffic`) — таблица модуля трафика: этот модуль её не пишет, а просит
завести вместе с записью (порт `Rows` в `ops.py`).

Видимость пары переезда. В окне переезда у устройства две записи на двух
интерфейсах; человеку показывается одна. Идёт переезд — видна НОВАЯ запись
пары; не идёт — СТАРАЯ (так выглядит состояние после отмены: двойники живы,
выдаются старые конфиги). Висячая ссылка двойника (старую запись убрала
сверка) читается как «пары нет»: иначе двойник пропал бы из всех списков, а
пир его работал бы.

Маска причин блокировки меняется одним `UPDATE` с побитовой операцией: чтение,
правка и запись из двух потоков теряли бы бит, поставленный между ними.
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final, Iterable, Mapping

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import Kernel

_COLS: Final = ("d.id, d.client_id, d.name, d.private_key, d.public_key, d.preshared_key, d.address, "
                "d.block_reason, d.routing_on, d.iface, d.twin_of, d.created_at, d.holder_client_id")
# идёт переезд: старая запись пары не видна
_NEW_ONLY: Final = "d.id NOT IN (SELECT twin_of FROM devices WHERE twin_of IS NOT NULL)"
# не идёт: не виден двойник живой старой записи
_OLD_ONLY: Final = "(d.twin_of IS NULL OR NOT EXISTS (SELECT 1 FROM devices o WHERE o.id = d.twin_of))"
# колонки, которые прежний слой правит точечно
FIELDS: Final = frozenset({"name", "private_key", "block_reason", "client_id", "routing_on", "holder_client_id",
                           "iface", "twin_of", "public_key", "preshared_key", "address"})

Row = sqlite3.Row


def _visible(running: bool) -> str:
    return _NEW_ONLY if running else _OLD_ONLY


def _slots(n: int) -> str:
    return ", ".join("?" for _ in range(n))


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)
        self._kernel: Final = kernel

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        """Пачка чтений одного ответа — состояние базы на вход."""
        return self._kernel.snapshot()

    def _q(self, sql: str, args: Iterable[object] = ()) -> sqlite3.Cursor:
        return self._db.conn().execute(sql, tuple(args))

    # ── чтение ───────────────────────────────────────────────────────────────

    def get(self, device: int) -> Row | None:
        row: Row | None = self._q(f"SELECT {_COLS} FROM devices d WHERE d.id = ?", (device,)).fetchone()
        return row

    def twin(self, device: int) -> Row | None:
        """Двойник переезда старой записи `device`."""
        row: Row | None = self._q(f"SELECT {_COLS} FROM devices d WHERE d.twin_of = ?", (device,)).fetchone()
        return row

    def page(self, profile: int, running: bool, after: int, limit: int) -> list[Row]:
        """Записи владельца по одной на устройство, по возрастанию номера, начиная за `after`."""
        return list(self._q(f"SELECT {_COLS} FROM devices d WHERE d.client_id = ? AND {_visible(running)} "
                            "AND d.id > ? ORDER BY d.id LIMIT ?", (profile, after, limit)))

    def visible(self, profile: int, running: bool) -> list[Row]:
        """Все записи владельца по одной на устройство."""
        return list(self._q(f"SELECT {_COLS} FROM devices d WHERE d.client_id = ? AND {_visible(running)} "
                            "ORDER BY d.id", (profile,)))

    def held(self, holder: int, running: bool) -> list[Row]:
        """Переданные профилю-держателю — по одной записи на устройство, в порядке передачи."""
        return list(self._q(f"SELECT {_COLS} FROM devices d WHERE d.holder_client_id = ? AND {_visible(running)} "
                            "ORDER BY d.created_at, d.id", (holder,)))

    def count(self, profile: int, running: bool) -> int:
        """Записей владельца по одной на устройство — `COUNT`, без сборки строк."""
        row = self._q(f"SELECT COUNT(*) AS n FROM devices d WHERE d.client_id = ? AND {_visible(running)}",
                      (profile,)).fetchone()
        return int(row["n"])

    def all(self) -> list[Row]:
        """Все записи, двойники тоже."""
        return list(self._q(f"SELECT {_COLS} FROM devices d ORDER BY d.id"))

    def addresses(self) -> set[str]:
        return {str(r["address"]) for r in self._q("SELECT address FROM devices")}

    def blocked_addresses(self) -> list[str]:
        """Адреса записей с любой причиной блокировки."""
        return [str(r["address"]) for r in self._q("SELECT address FROM devices WHERE block_reason != 0")]

    def twins(self) -> dict[int, int]:
        """Старая запись → её двойник, одним запросом."""
        return {int(r["twin_of"]): int(r["id"]) for r in
                self._q("SELECT id, twin_of FROM devices WHERE twin_of IS NOT NULL")}

    def ifaces(self) -> list[str]:
        """Сырые значения интерфейса записей (пустое — интерфейс по умолчанию)."""
        return [str(r["iface"]) for r in self._q("SELECT DISTINCT iface FROM devices ORDER BY iface")]

    def names_by_address(self, addresses: list[str]) -> dict[str, str]:
        if not addresses:
            return {}
        rows = self._q(f"SELECT address, name FROM devices WHERE address IN ({_slots(len(addresses))})", addresses)
        return {str(r["address"]): str(r["name"] or "") for r in rows}

    def archived_names_by_address(self, addresses: list[str]) -> dict[str, str]:
        """Последнее имя удалённого устройства на адрес (запись истории без имени — мимо)."""
        if not addresses:
            return {}
        rows = self._q(f"SELECT address, name FROM devices_histories WHERE address IN ({_slots(len(addresses))}) "
                       "ORDER BY archived_at, id", addresses)
        return {str(r["address"]): str(r["name"] or "") for r in rows if r["name"]}

    # ── запись ───────────────────────────────────────────────────────────────

    def insert(self, client_id: int, name: str, private_key: str | None, public_key: str, preshared_key: str,
               address: str, block_reason: int, iface: str, twin_of: int | None, at: str) -> int:
        """Запись устройства; строку его счётчиков заводит вызывающий той же транзакцией."""
        cur = self._q("INSERT INTO devices (client_id, name, private_key, public_key, preshared_key, address, "
                      "block_reason, iface, twin_of, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      (client_id, name, private_key, public_key, preshared_key, address, block_reason, iface,
                       twin_of, at))
        return int(cur.lastrowid or 0)

    def delete(self, device: int) -> None:
        self._q("DELETE FROM devices WHERE id = ?", (device,))

    def put(self, device: int, cols: Mapping[str, object]) -> None:
        """Точечная правка колонок записи (имена — из `FIELDS`)."""
        bad = set(cols) - FIELDS
        if bad:
            raise ValueError(f"devices: неизвестные колонки {sorted(bad)}")
        if cols:
            sets = ", ".join(f"{c} = ?" for c in cols)
            self._q(f"UPDATE devices SET {sets} WHERE id = ?", (*cols.values(), device))

    def mask(self, device: int, or_bits: int, and_bits: int) -> int | None:
        """Маска = (маска | or_bits) & and_bits; ответ — маска после записи, `None` — записи нет."""
        with self._db.tx() as cur:
            cur.execute("UPDATE devices SET block_reason = (block_reason | ?) & ? WHERE id = ?",
                        (or_bits, and_bits, device))
            row = cur.execute("SELECT block_reason FROM devices WHERE id = ?", (device,)).fetchone()
        return None if row is None else int(row["block_reason"])

    def iface_normalize(self, default: str) -> int:
        """Явное имя интерфейса по умолчанию — пустой строкой; ответ — сколько записей правлено."""
        return int(self._q("UPDATE devices SET iface = '' WHERE iface = ?", (default,)).rowcount)

    # ── истории ──────────────────────────────────────────────────────────────

    def archive(self, row: Row, traffic_limit: int | None, at: str, reason: str) -> None:
        """Снимок записи перед удалением; предел трафика — на момент снимка (его даёт вызывающий)."""
        self._q("INSERT INTO devices_histories (device_id, client_id, name, public_key, address, block_reason, "
                "traffic_limit, created_at, archived_at, close_reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (row["id"], row["client_id"], row["name"], row["public_key"], row["address"], row["block_reason"],
                 traffic_limit, row["created_at"], at, reason))
