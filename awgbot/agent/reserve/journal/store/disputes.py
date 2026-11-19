"""disputes.py — строки сводки спорного переноса хвоста (`model.TailRow`): чья строка, чьё значение, кто занял
уникальное.

Строка сводки называет профиль и устройство номерами (имена — у бота), имя записи — её собственной колонкой `name`.
Профиль строки находится по ссылкам реестра: строка профиля — своим номером; строка со ссылкой на профиль — по ней;
строка со ссылкой на устройство — профилем устройства; строка, на которую ссылается профиль (участник), — тем
профилем; строка со ссылкой на такую — через неё. Значения колонок, которые реестр прячет (`hidden`), и значение
ключа состояния в сводку не идут: на их месте пусто и пометка `secret`; ключ строки с такой колонкой — тоже.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Final, Literal

from awgbot.agent.reserve.journal.store._rows import DEVICE, PROFILE, Rows, Values, as_int, fetch, holds
from awgbot.agent.reserve.journal.store.classes import qname
from awgbot.agent.reserve.journal.store.model import TailKind, TailRow

Won = Literal["holder", "tail"]
HOLDER: Final[Won] = "holder"
TAIL: Final[Won] = "tail"


def _txt(v: object) -> str | None:
    return None if v is None else str(v)[:256]


@dataclass
class Draft:
    """Строка сводки до маскировки: `won` правится, если правка события в итоге не встала."""
    kind: TailKind
    table: str
    key: Values
    won: Won
    col: str | None = None
    tail: object = None
    kept: object = None
    profile: int | None = None
    device: int | None = None
    name: str | None = None
    taken: tuple[int | None, int | None] = field(default=(None, None))     # (устройство, профиль)

    def final(self, rows: Rows) -> TailRow:
        hidden = rows.hidden(self.table)
        secret = (self.col is not None and self.col in hidden) or any(c in hidden for c in self.key)
        return TailRow(kind=self.kind, won=self.won, table=self.table[:64], col=self.col,
                       secret=secret, tail=None if secret else _txt(self.tail),
                       kept=None if secret else _txt(self.kept), profile=_num(self.profile),
                       device=_num(self.device), name=self.name[:64] if self.name else None,
                       taken_device=_num(self.taken[0]), taken_profile=_num(self.taken[1]))


def _num(v: int | None) -> int | None:
    return v if v is not None and v >= 0 else None


class Finder:
    """Профиль, устройство и имя строки по ссылкам реестра — на базе держателя."""

    def __init__(self, rows: Rows, cur: sqlite3.Cursor) -> None:
        self._rows: Final = rows
        self._cur: Final = cur

    def _one(self, table: str, col: str, ident: object) -> Values | None:
        idc = self._rows.id_col(table)
        if not idc or as_int(ident) is None:
            return None
        return fetch(self._cur, f"SELECT * FROM main.{qname(table)} WHERE {qname(col or idc)} = ?", (ident,))

    def _profile_of_row(self, table: str, ident: object) -> int | None:
        """Профиль строки таблицы со своим номером: по её ссылкам или по ссылке профиля на неё."""
        if table == PROFILE:
            return as_int(ident)
        row = self._one(table, "", ident)
        if row is not None:
            got = self._direct(table, row)
            if got is not None:
                return got
        back = self._rows.ref_col(PROFILE, table, {})
        if back is not None:
            hit = self._one(PROFILE, back, ident)
            if hit is not None:
                return as_int(hit.get(self._rows.id_col(PROFILE)))
        return None

    def _direct(self, table: str, values: Values) -> int | None:
        """Профиль по ссылке строки на профиль либо на устройство."""
        for parent, col, when in self._rows.refs_from(table):
            if parent == PROFILE and holds(when, values) and values.get(col) is not None:
                return as_int(values[col])
        dev = self.device(table, {}, values)
        if dev is not None and table != DEVICE:
            row = self._one(DEVICE, "", dev)
            if row is not None:
                owner = self._rows.ref_col(DEVICE, PROFILE, row)
                return as_int(row.get(owner)) if owner else None
        return None

    def profile(self, table: str, k: Values, vals: Values) -> int | None:
        """Профиль, к которому относится строка (ключ и значения — в номерах держателя)."""
        idc = self._rows.id_col(table)
        if table == PROFILE:
            return as_int(k.get(idc)) if idc else None
        values = {**k, **vals}
        got = self._direct(table, values)
        if got is not None:
            return got
        if table == DEVICE:
            return None
        if idc and k.get(idc) is not None:
            got = self._profile_of_row(table, k[idc])
            if got is not None:
                return got
        for parent, col, when in self._rows.refs_from(table):
            if parent not in (PROFILE, DEVICE) and values.get(col) is not None and holds(when, values):
                got = self._profile_of_row(parent, values[col])
                if got is not None:
                    return got
        return None

    def device(self, table: str, k: Values, vals: Values) -> int | None:
        """Устройство строки: своим номером или ссылкой на устройство."""
        if table == DEVICE:
            idc = self._rows.id_col(DEVICE)
            return as_int(k.get(idc)) if idc else None
        values = {**k, **vals}
        col = self._rows.ref_col(table, DEVICE, values)
        return as_int(values.get(col)) if col else None

    def row(self, table: str, k: Values, *, any_row: bool = False) -> Values | None:
        """Строка держателя по ключу. Правке и удалению хвоста видна только общая строка; `any_row` — кто занял
        уникальное значение, спрашивают у всех строк."""
        if not k:
            return None
        where, args = self._rows.where(k, table, shared=not any_row)
        return fetch(self._cur, f"SELECT * FROM main.{qname(table)}{where}", args)

    def taken(self, table: str, vals: Values) -> tuple[str | None, tuple[int | None, int | None]]:
        """Чья строка держателя заняла уникальное значение вставки хвоста: колонка, (устройство, профиль)."""
        for cols in self._rows.unique(table):
            if any(vals.get(c) is None for c in cols):
                continue
            got = self.row(table, {c: vals[c] for c in cols}, any_row=True)
            if got is None:
                continue
            idc = self._rows.id_col(table)
            key = {idc: got[idc]} if idc and idc in got else {}
            return cols[-1], (self.device(table, key, got), self.profile(table, key, got))
        return None, (None, None)

    def name(self, table: str, k: Values) -> str | None:
        """Имя строки держателя до правки (профиль и устройство)."""
        if table not in (PROFILE, DEVICE):
            return None
        got = self.row(table, k)
        return str(got["name"]) if got is not None and got.get("name") is not None else None


__all__ = ["Draft", "Finder", "HOLDER", "TAIL", "Won"]
