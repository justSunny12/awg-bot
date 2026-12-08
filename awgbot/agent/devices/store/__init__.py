"""store — хранилище модуля devices: записи устройств, их снимки и отметка первого устройства
администратора. Таблицы — `schema.py`.

Видимость пары переезда. В окне переезда у устройства две записи на двух интерфейсах; человеку
показывается одна. Идёт переезд — видна НОВАЯ запись пары; не идёт — СТАРАЯ (так выглядит
состояние после отмены: двойники живы, выдаются старые конфиги). Висячая ссылка двойника (первой
записи уже нет) читается как «пары нет»: иначе двойник пропал бы из всех списков, а пир его работал
бы.

Отметка первого устройства администратора — ключ состояния модуля (`st_devices`): номер выданного
устройства, `0` — выдано, номер не известен. Отметка — факт этой установки.
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final, Iterable, Mapping

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.kernel.wholedb import Ro

MODULE: Final = "devices"
BOOTSTRAP: Final = "admin_bootstrap_device"
_UNIQUE: Final = "SQLITE_CONSTRAINT_UNIQUE"

_COLS: Final = ("d.id, d.client_id, d.name, d.private_key, d.public_key, d.preshared_key, d.address, d.iface, "
                "d.is_gateway, d.twin_of, d.created_at, d.holder_client_id")
# идёт переезд: старая запись пары не видна
_NEW_ONLY: Final = "d.id NOT IN (SELECT twin_of FROM devices WHERE twin_of IS NOT NULL)"
# не идёт: не виден двойник живой старой записи
_OLD_ONLY: Final = "(d.twin_of IS NULL OR NOT EXISTS (SELECT 1 FROM devices o WHERE o.id = d.twin_of))"
# колонки, которые модуль правит точечно
FIELDS: Final = frozenset({"name", "private_key", "public_key", "client_id", "holder_client_id", "iface", "twin_of",
                           "is_gateway"})
# колонки, которые переносит слияние восстанавливаемой копии (запись второй базы на место строки результата)
RECORD: Final = FIELDS | {"preshared_key", "address", "created_at"}

Row = sqlite3.Row


def _visible(show_new: bool) -> str:
    return _NEW_ONLY if show_new else _OLD_ONLY


def _marks(n: int) -> str:
    return ", ".join("?" for _ in range(n))


_MINE: Final = ("devices",)

class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._db: Final = storebase.Store(kernel, module=MODULE)
        self._kernel: Final = kernel
        self._state: Final = State(kernel, "st_devices", owner=MODULE, strict=strict)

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
        """Двойник переезда первой записи `device`."""
        row: Row | None = self._q(f"SELECT {_COLS} FROM devices d WHERE d.twin_of = ?", (device,)).fetchone()
        return row

    def partners(self, rows: list[Row]) -> list[Row]:
        """Вторые записи пар для строк одного чтения — одним запросом: двойники этих строк и первые записи,
        на которые они ссылаются (висячей ссылке ответа нет)."""
        if not rows:
            return []
        ids = [int(r["id"]) for r in rows]
        firsts = [int(r["twin_of"]) for r in rows if r["twin_of"] is not None]
        refs = f" OR d.id IN ({_marks(len(firsts))})" if firsts else ""
        return list(self._q(f"SELECT {_COLS} FROM devices d WHERE d.twin_of IN ({_marks(len(ids))}){refs}",
                            [*ids, *firsts]))

    def by_pubkey(self, public_key: str) -> Row | None:
        row: Row | None = self._q(f"SELECT {_COLS} FROM devices d WHERE d.public_key = ?", (public_key,)).fetchone()
        return row

    def by_address(self, address: str) -> Row | None:
        row: Row | None = self._q(f"SELECT {_COLS} FROM devices d WHERE d.address = ?", (address,)).fetchone()
        return row

    def page(self, profile: int, show_new: bool, after: int, limit: int) -> list[Row]:
        """Записи владельца по одной на устройство, по возрастанию номера, начиная за `after`."""
        return list(self._q(f"SELECT {_COLS} FROM devices d WHERE d.client_id = ? AND {_visible(show_new)} "
                            "AND d.id > ? ORDER BY d.id LIMIT ?", (profile, after, limit)))

    def of_owner(self, profile: int, show_new: bool) -> list[Row]:
        """Записи владельца по одной на устройство: в слотах шлюзов первыми, дальше по времени заведения."""
        return list(self._q(f"SELECT {_COLS} FROM devices d WHERE d.client_id = ? AND {_visible(show_new)} "
                            "ORDER BY d.is_gateway DESC, d.created_at, d.id", (profile,)))

    def owner_records(self, profile: int) -> list[Row]:
        """Все записи владельца, обе записи пары тоже."""
        return list(self._q(f"SELECT {_COLS} FROM devices d WHERE d.client_id = ? ORDER BY d.id", (profile,)))

    def held(self, holder: int, show_new: bool) -> list[Row]:
        """Переданные профилю-держателю — по одной записи на устройство, в порядке заведения."""
        return list(self._q(f"SELECT {_COLS} FROM devices d WHERE d.holder_client_id = ? AND {_visible(show_new)} "
                            "ORDER BY d.created_at, d.id", (holder,)))

    def held_records(self, holder: int) -> list[Row]:
        """Все записи, которые держит профиль, обе записи пары тоже."""
        return list(self._q(f"SELECT {_COLS} FROM devices d WHERE d.holder_client_id = ? ORDER BY d.id",
                            (holder,)))

    def lent(self, profile: int, show_new: bool) -> list[Row]:
        """Свои записи профиля, переданные держателям, — по одной на устройство."""
        return list(self._q(f"SELECT {_COLS} FROM devices d WHERE d.client_id = ? AND d.holder_client_id IS NOT NULL "
                            f"AND {_visible(show_new)} ORDER BY d.created_at, d.id", (profile,)))

    def count(self, profile: int, show_new: bool) -> int:
        """Записей владельца по одной на устройство — `COUNT`, без сборки строк."""
        row = self._q(f"SELECT COUNT(*) AS n FROM devices d WHERE d.client_id = ? AND {_visible(show_new)}",
                      (profile,)).fetchone()
        return int(row["n"])

    def all(self) -> list[Row]:
        """Все записи, двойники тоже."""
        return list(self._q(f"SELECT {_COLS} FROM devices d ORDER BY d.id"))

    def addresses(self) -> set[str]:
        return {str(r["address"]) for r in self._q("SELECT address FROM devices")}

    def archived_names(self, addresses: list[str]) -> dict[str, str]:
        """Последнее имя снятого устройства на адрес (запись истории без имени — мимо)."""
        if not addresses:
            return {}
        rows = self._q(f"SELECT address, name FROM devices_histories WHERE address IN ({_marks(len(addresses))}) "
                       "ORDER BY archived_at, id", addresses)
        return {str(r["address"]): str(r["name"]) for r in rows if r["name"]}

    # ── запись ───────────────────────────────────────────────────────────────

    def insert(self, *, profile: int, name: str, private_key: str | None, public_key: str, preshared_key: str,
               address: str, iface: str, at: str, holder: int | None = None, gateway: bool = False,
               twin_of: int | None = None) -> int | None:
        """Запись устройства; адрес или ключ уже за другой записью (отказ уникальности базы) — `None`, запись
        не легла; прочие отказы базы — наружу."""
        try:
            cur = self._q("INSERT INTO devices (client_id, name, private_key, public_key, preshared_key, address, "
                          "iface, is_gateway, twin_of, created_at, holder_client_id) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                          (profile, name, private_key, public_key, preshared_key, address, iface, 1 if gateway else 0,
                           twin_of, at, holder))
        except sqlite3.IntegrityError as e:
            if getattr(e, "sqlite_errorname", "") != _UNIQUE:
                raise
            return None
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

    def iface_promoted(self, old: str, new: str) -> int:
        """Имена интерфейса у записей при повышении `new` в основные: пустое → `old`, затем `new` → пустое.
        Порядок — смысл: наоборот, записи нового получили бы имя прежнего. Ответ — сколько записей правлено."""
        kept = self._q("UPDATE devices SET iface = ? WHERE iface = ''", (old,)).rowcount
        moved = self._q("UPDATE devices SET iface = '' WHERE iface = ?", (new,)).rowcount
        return int(kept) + int(moved)

    def holder_clear(self, holder: int) -> list[int]:
        """Держатель снимается со всех записей, которые он держал; ответ — номера этих записей."""
        ids = [int(r["id"]) for r in self._q("SELECT id FROM devices WHERE holder_client_id = ?", (holder,))]
        if ids:
            self._q("UPDATE devices SET holder_client_id = NULL WHERE holder_client_id = ?", (holder,))
        return ids

    # ── истории ──────────────────────────────────────────────────────────────

    def archive(self, row: Row, at: str, reason: str) -> None:
        """Снимок записи перед снятием."""
        self._q("INSERT INTO devices_histories (device_id, client_id, name, public_key, address, created_at, "
                "archived_at, close_reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (row["id"], row["client_id"], row["name"], row["public_key"], row["address"], row["created_at"], at,
                 reason))

    def friend_archive(self, device: int, profile: int | None, who: str | None, status: str, at: str,
                       reason: str) -> None:
        """Эпизод передачи — в историю (`pending` — код не предъявлен, `active` — держатель был)."""
        self._q("INSERT INTO device_friend_histories (device_id, client_id, who, friend_status, archived_at, "
                "close_reason) VALUES (?, ?, ?, ?, ?, ?)", (device, profile, who, status, at, reason))

    # ── отметка первого устройства администратора ────────────────────────────

    def bootstrap(self) -> int | None:
        """Номер первого устройства администратора; `0` — выдано, номер не известен; `None` — не выдано.
        Запись, которую не разобрать, читается как «выдано, номер не известен»: второй раз первое
        устройство не выдаётся."""
        raw = self._state.get(BOOTSTRAP)
        if raw is None:
            return None
        try:
            return max(0, int(raw))
        except ValueError:
            return 0

    def bootstrap_put(self, device: int) -> None:
        self._state.put(BOOTSTRAP, str(int(device)))

    def bootstrap_drop(self) -> None:
        self._state.delete(BOOTSTRAP)

    # ── слияние восстанавливаемой копии: вторая база — только чтением ────────

    @staticmethod
    def other_records(other: Ro) -> list[Row]:
        return other.rows(_MINE, f"SELECT {_COLS} FROM devices d ORDER BY d.id")

    @staticmethod
    def other_gateways(other: Ro) -> list[Row]:
        """Записи в слотах второй базы с их парами переезда (в обе стороны): первые записи пар — раньше
        двойников, чтобы номер первой был известен, когда переносится вторая."""
        return other.rows(_MINE, f"SELECT {_COLS} FROM devices d WHERE d.is_gateway = 1 "
                          "OR d.twin_of IN (SELECT id FROM devices WHERE is_gateway = 1) "
                          "OR d.id IN (SELECT twin_of FROM devices WHERE is_gateway = 1 AND twin_of IS NOT NULL) "
                          "ORDER BY d.twin_of IS NOT NULL, d.id")

    def record_put(self, device: int, cols: Mapping[str, object]) -> None:
        """Все колонки записи разом (перенос записи второй базы на место строки результата; имена — из
        `RECORD`)."""
        bad = set(cols) - RECORD
        if bad:
            raise ValueError(f"devices: неизвестные колонки {sorted(bad)}")
        sets = ", ".join(f"{c} = ?" for c in cols)
        self._q(f"UPDATE devices SET {sets} WHERE id = ?", (*cols.values(), device))


__all__ = ["BOOTSTRAP", "FIELDS", "MODULE", "RECORD", "Row", "Store"]
