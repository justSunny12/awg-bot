"""replica.py — часть `db` пакета: согласованный снимок своей базы, очищенный циклом по реестру владения.

Снимок — `Kernel.copy_to` в отдельный файл (живая база не трогается); копия открывается своим ядром без обращений
«соединение открыто» (триггеров журнала на ней нет) и без проверки внешних ключей: строки режутся по реестру, а не
по порядку ссылок. Что делается с каждой таблицей копии — только по её записи в реестре:
- `replica.pkg = "out"`, класс «история» (или поле `history`) — строки прочь; таблицы без записи в реестре — тоже
  (того, чего реестр не описал, второй стороне не везём);
- колонки класса «секрет» — пусто (`NULL`, у колонки `NOT NULL` — пустая строка); колонки `trim` — значением реестра;
- строки не из условия `rows` — прочь (те же строки, что журнал считает местными);
- таблицы состояния — остаются только ключи с `replica = "in"`, ключ с началом `replica = "never"` — прочь.
Затем `VACUUM` в режиме журнала `DELETE`: секретов нет и в свободных страницах файла, файла WAL нет. Сторож реплики
(`assert_clean`) — тот же цикл по готовым байтам: не так — `PkgFailed("parts")` (сборка не проходит молча).

Отметки журнала (`marks`) читаются из той же копии до очистки: линия базы, эпоха, последний номер события и строки
счётчиков (события и строки по эти номера в снимке учтены), месяц последнего сброса, метка «журнал гостя уже
перенесён» строки автомата журнала.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Mapping

from awgbot.agent.kernel import schema as kschema
from awgbot.agent.kernel import state as kstate
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.fsm.table import Row
from awgbot.agent.reserve.journal.store.api import JournalStore
from awgbot.agent.reserve.journal.store.model import JrnMeta
from awgbot.agent.reserve.journal.store.schema import COUNTS, EVENTS
from awgbot.agent.reserve.package.model import PkgFailed
from awgbot.agent.wire.pair.st import StMark
from awgbot.proto.owners import Record, Registry

Con = kstate.Con

SECRET: Final = "секрет"
HISTORY: Final = "история"
MONTH_KEY: Final = "last_monthly_reset"          # ключ `traffic`: месяц последнего сброса — отметка снимка


@dataclass(frozen=True)
class CopyMarks:
    """Отметки журнала копии базы: линия, эпоха, последние номера события и строки счётчиков, месяц сброса, метка
    перенесённого журнала гостя (эпоха и номер; 0 — нет)."""
    line: str
    e: int
    i: int
    cs: int
    month: str
    moved_e: int = 0
    moved_upto: int = 0


def _tables(con: Con) -> list[str]:
    return [str(r[0]) for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def _columns(con: Con, table: str) -> dict[str, bool]:
    """Колонка → `NOT NULL`."""
    return {str(r[1]): bool(r[3]) for r in con.execute(f'PRAGMA table_info("{table}")')}


def _classes(rec: Record) -> tuple[str, dict[str, str]]:
    """(класс таблицы, {колонка: класс}) — класс журнала строкой на таблицу или по колонкам с умолчанием `*`."""
    jrn = rec.data.get("jrn", "")
    if isinstance(jrn, Mapping):
        return str(jrn.get("*", "")), {str(c): str(v) for c, v in jrn.items() if c != "*"}
    return str(jrn), {}


def _replica(rec: Record) -> str:
    rep = rec.data.get("replica")
    return str(rep.get("pkg", "")) if isinstance(rep, Mapping) else str(rep or "")


def _rows_sql(rows: Mapping[str, tuple[str, ...]]) -> tuple[str, tuple[str, ...]]:
    """Условие общей строки: каждая названная колонка несёт одно из значений (как у журнала и слияния)."""
    sql = " AND ".join(f'"{col}" IN (' + ", ".join("?" * len(vals)) + ")" for col, vals in rows.items())
    return sql, tuple(v for vals in rows.values() for v in vals)


class Replica:
    """Снимок базы для пакета и сторож реплики. Копия живёт во временном каталоге 0700 и стирается в любом исходе."""

    def __init__(self, kernel: Kernel, registry: Registry, journal: JournalStore) -> None:
        self._kernel: Final = kernel
        self._reg: Final = registry
        self._journal: Final = journal
        self._state: Final = frozenset(r.name for r in registry.of_kind("state"))
        self._never: Final = registry.state_prefixes(replica="never")

    # ── снимок ───────────────────────────────────────────────────────────────
    def make(self, *, marks: bool) -> tuple[bytes, CopyMarks | None]:
        """Реплика и при `marks` — отметки журнала той же копии. Копия не снялась или не прочиталась —
        `PkgFailed("parts")` с текстом системы."""
        folder = tempfile.mkdtemp(prefix="rsv-rep-")
        path = Path(folder) / "rep.db"
        try:
            try:
                self._kernel.copy_to(path)
            except OSError as e:
                raise PkgFailed("store", type(e).__name__) from None
            copy = Kernel(path)
            try:
                con = copy.conn()
                con.execute("PRAGMA foreign_keys = OFF")
                con.execute("PRAGMA journal_mode = DELETE")
                got: CopyMarks | None = None
                with copy.tx() as cur:
                    if marks:
                        meta = self._journal.meta(cur)
                        row = None if meta.absent else self._journal.load(cur, "jrn_meta")
                        got = self._marks(cur, meta, row)
                    self._strip(cur)
                con.execute("VACUUM")
            except PkgFailed:
                raise
            except Exception as e:                        # noqa: BLE001 — ошибка базы копии: сборка не прошла
                raise PkgFailed("parts", type(e).__name__) from None
            finally:
                copy.close()
            return path.read_bytes(), got
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    @staticmethod
    def _marks(con: Con, meta: JrnMeta, row: Row | None) -> CopyMarks:
        if meta.absent:
            return CopyMarks(line=str(kstate.get(con, kschema.DB_LINE) or ""), e=0, i=0, cs=0,
                             month=str(kstate.get(con, MONTH_KEY) or ""))
        moved = getattr(row.data, "gj_moved", None) if row is not None else None
        seq = {str(r[0]): int(r[1]) for r in con.execute(
            "SELECT name, seq FROM sqlite_sequence WHERE name IN (?, ?)", (EVENTS, COUNTS))}
        return CopyMarks(line=str(kstate.get(con, kschema.DB_LINE) or ""), e=int(meta.epoch), i=seq.get(EVENTS, 0),
                         cs=seq.get(COUNTS, 0), month=str(kstate.get(con, MONTH_KEY) or ""),
                         moved_e=moved.e if isinstance(moved, StMark) else 0,
                         moved_upto=moved.upto if isinstance(moved, StMark) else 0)

    def _strip(self, con: Con) -> None:
        for table in _tables(con):
            if table in self._state:
                self._keep_keys(con, table)
                continue
            rec = self._reg.db(table)
            whole, cols = _classes(rec) if rec is not None else ("", {})
            if rec is None or _replica(rec) == "out" or whole in (HISTORY, SECRET) or rec.facts.history_at:
                con.execute(f'DELETE FROM "{table}"')
                continue
            have = _columns(con, table)
            trim = {c: v for c, v in rec.facts.trim.items() if c in have}
            for col, cls in cols.items():
                if cls == SECRET and col in have and col not in trim:
                    con.execute(f'UPDATE "{table}" SET "{col}" = ?', ("" if have[col] else None,))
            for col, value in trim.items():
                con.execute(f'UPDATE "{table}" SET "{col}" = ?', (value,))
            if rec.rows and all(c in have for c in rec.rows):
                sql, args = _rows_sql(rec.rows)
                con.execute(f'DELETE FROM "{table}" WHERE NOT ({sql})', args)

    def _rides(self, key: str, table: str) -> bool:
        found = self._reg.find_state(key, table=table)
        return found is not None and found.replica == "in" and not key.startswith(self._never)

    def _keep_keys(self, con: Con, table: str) -> None:
        drop = [str(r[0]) for r in con.execute(f'SELECT key FROM "{table}"') if not self._rides(str(r[0]), table)]
        con.executemany(f'DELETE FROM "{table}" WHERE key = ?', [(k,) for k in drop])

    # ── сторож ───────────────────────────────────────────────────────────────
    def assert_clean(self, db: bytes) -> None:
        """Тот же цикл по готовым байтам: строки таблиц, которые не едут, секреты, обрезка, местные строки, лишние
        ключи состояния — `PkgFailed("parts", "<что>:<таблица>")` (без значений)."""
        folder = tempfile.mkdtemp(prefix="rsv-chk-")
        path = Path(folder) / "chk.db"
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(db)
            copy = Kernel(path)
            try:
                bad = self._dirty(copy.conn())
            except Exception as e:                        # noqa: BLE001 — не база: сборка не прошла
                raise PkgFailed("parts", type(e).__name__) from None
            finally:
                copy.close()
            if bad:
                raise PkgFailed("parts", bad)
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def _dirty(self, con: Con) -> str:
        def count(sql: str, args: tuple[object, ...] = ()) -> int:
            return int(con.execute(sql, args).fetchone()[0])

        for table in _tables(con):
            if table in self._state:
                if any(not self._rides(str(r[0]), table) for r in con.execute(f'SELECT key FROM "{table}"')):
                    return f"state:{table}"
                continue
            rec = self._reg.db(table)
            whole, cols = _classes(rec) if rec is not None else ("", {})
            if rec is None or _replica(rec) == "out" or whole in (HISTORY, SECRET) or rec.facts.history_at:
                if count(f'SELECT COUNT(*) FROM "{table}"'):
                    return f"rows:{table}"
                continue
            have = _columns(con, table)
            trim = {c: v for c, v in rec.facts.trim.items() if c in have}
            for col, cls in cols.items():
                if cls == SECRET and col in have and col not in trim and count(
                        f'SELECT COUNT(*) FROM "{table}" WHERE "{col}" IS NOT NULL AND "{col}" != \'\''):
                    return f"secret:{table}"
            for col, value in trim.items():
                if count(f'SELECT COUNT(*) FROM "{table}" WHERE "{col}" IS NOT ?', (value,)):
                    return f"trim:{table}"
            if rec.rows and all(c in have for c in rec.rows):
                sql, args = _rows_sql(rec.rows)
                if count(f'SELECT COUNT(*) FROM "{table}" WHERE NOT ({sql})', args):
                    return f"local:{table}"
        return ""


__all__ = ["CopyMarks", "Replica"]
