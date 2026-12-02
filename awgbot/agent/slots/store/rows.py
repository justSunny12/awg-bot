"""rows.py — запросы к строкам слотов (`gateways`).

Порядок везде один — по номеру слота. Признак «предпочтительный» в порядок не входит: его читает только
маршрутизация, выбирая несущего, — иначе порядок строк стал бы вторым, неявным носителем признака.

Записи идут в транзакции вызывающего (вложенная транзакция ядра — часть внешней); правка — методом на колонку,
имени колонки строкой у вызывающих нет.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Final, Iterable, Mapping

from awgbot.agent.kernel import storebase

_COLS: Final = "id, device_id, link_if, link_port, link_cidr, preferred, lan_subnets, label, lan_mode, created_at"
_ORDER: Final = " ORDER BY id"


@dataclass(frozen=True)
class SlotRow:
    """Строка слота как она лежит: подсети — по порядку записи, без повторов; моменты — строкой хранения."""
    id: int
    device: int
    link_if: str
    link_port: int
    link_cidr: str
    preferred: bool
    lan_subnets: tuple[str, ...]
    label: str
    lan_mode: bool
    created_at: str


def _row(r: sqlite3.Row) -> SlotRow:
    return SlotRow(id=int(r["id"]), device=int(r["device_id"]), link_if=str(r["link_if"]),
                   link_port=int(r["link_port"]), link_cidr=str(r["link_cidr"]), preferred=bool(r["preferred"]),
                   lan_subnets=tuple(dict.fromkeys(str(r["lan_subnets"] or "").split())), label=str(r["label"] or ""),
                   lan_mode=bool(r["lan_mode"]), created_at=str(r["created_at"]))


class Rows:
    def __init__(self, db: storebase.Store) -> None:
        self._db: Final = db

    def _q(self, sql: str, args: tuple[object, ...] = ()) -> sqlite3.Cursor:
        return self._db.conn().execute(sql, args)

    # ── чтение ───────────────────────────────────────────────────────────────
    def all(self) -> list[SlotRow]:
        return [_row(r) for r in self._q(f"SELECT {_COLS} FROM gateways" + _ORDER)]

    def get(self, slot: int) -> SlotRow | None:
        r = self._q(f"SELECT {_COLS} FROM gateways WHERE id = ?", (int(slot),)).fetchone()
        return None if r is None else _row(r)

    def of_devices(self, devices: Iterable[int]) -> SlotRow | None:
        """Слот, стоящий на одной из записей (запись и её пара переезда); у двух — первый по порядку."""
        ids = tuple(int(d) for d in devices)
        if not ids:
            return None
        marks = ", ".join("?" for _ in ids)
        r = self._q(f"SELECT {_COLS} FROM gateways WHERE device_id IN ({marks})" + _ORDER, ids).fetchone()
        return None if r is None else _row(r)

    # ── запись ───────────────────────────────────────────────────────────────
    def insert(self, *, slot: int, device: int, link_if: str, link_port: int, link_cidr: str, at: str,
               preferred: bool = False) -> None:
        """Строка нового слота (верный код сопряжения нового слота); `preferred` — первый слот вовсе; занятый
        номер, устройство, линк, порт или /30 — `sqlite3.IntegrityError`."""
        self._q(f"INSERT INTO gateways ({_COLS}) VALUES (?, ?, ?, ?, ?, ?, '', '', 0, ?)",
                (int(slot), int(device), link_if, int(link_port), link_cidr, 1 if preferred else 0, at))

    def preferred_put(self, slot: int | None) -> None:
        """Предпочтительный — только этот (`None` — ни одного): снятие и постановка в одной транзакции."""
        with self._db.tx():
            self._q("UPDATE gateways SET preferred = 0 WHERE preferred = 1")
            if slot is not None:
                self._q("UPDATE gateways SET preferred = 1 WHERE id = ?", (int(slot),))

    def label_put(self, slot: int, label: str) -> None:
        self._q("UPDATE gateways SET label = ? WHERE id = ?", (label, int(slot)))

    def lan_put(self, slot: int, nets: Iterable[str]) -> None:
        self._q("UPDATE gateways SET lan_subnets = ? WHERE id = ?", (" ".join(dict.fromkeys(nets)), int(slot)))

    def mode_put(self, slot: int, on: bool) -> None:
        self._q("UPDATE gateways SET lan_mode = ? WHERE id = ?", (1 if on else 0, int(slot)))

    def device_put(self, slot: int, device: int) -> None:
        self._q("UPDATE gateways SET device_id = ? WHERE id = ?", (int(device), int(slot)))

    def copy_put(self, row: Mapping[str, object]) -> bool:
        """Строка слота всеми колонками, как лежит во второй базе (слияние восстанавливаемой копии: устройство —
        уже номером результата); занятый номер, устройство, линк, порт или /30 — `False`, ничего не записано."""
        cols = [c.strip() for c in _COLS.split(",")]
        try:
            self._q(f"INSERT INTO gateways ({_COLS}) VALUES ({', '.join('?' for _ in cols)})",
                    tuple(row[c] for c in cols))
        except sqlite3.IntegrityError:
            return False
        return True

    def delete(self, slot: int) -> None:
        self._q("DELETE FROM gateways WHERE id = ?", (int(slot),))


__all__ = ["Rows", "SlotRow"]
