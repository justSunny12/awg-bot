"""wholedb.py — операторам всей базы: снимок рабочей базы в файл с вычисткой и чтение файла базы только на чтение.

Модулю, которому база нужна целиком (копия сервера, план восстановления), своё соединение не нужно: снимок
снимает ядро (`Kernel.copy_to`), а что в копию не идёт, вычищает по реестру владения (`state.strip_out`);
файл копии и рабочую базу читает читатель `Ro`. Запросы к таблицам модулей пишет сам модуль — ядро их только
исполняет, а знает лишь перечень таблиц базы и таблицы состояния. Отказ базы — `DbFileError`: имён `sqlite3`
модулю не нужно, и второго соединения с рабочей базой мимо ядра у него нет.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from types import TracebackType
from typing import NoReturn

from . import state as seam
from .db import Kernel
from .errors import DbFileError

# Строка запроса: доступ по имени столбца и по номеру.
Row = sqlite3.Row

_SIDES = ("-journal", "-wal", "-shm")


def _remove(target: str, suffixes: tuple[str, ...]) -> None:
    for suffix in suffixes:
        try:
            os.unlink(target + suffix)
        except OSError:
            pass


def _refused(target: str, e: BaseException) -> NoReturn:
    """Снимок не снялся: ни файла, ни спутников; отказ базы — `DbFileError`, прочее — как есть."""
    _remove(target, ("", *_SIDES))
    if isinstance(e, sqlite3.Error):
        raise DbFileError(str(e)) from e
    raise e


def copy_out(kernel: Kernel, path: str | Path) -> None:
    """Согласованный снимок рабочей базы в новый файл `path` (0600; есть — `FileExistsError`) без того, что в
    копию не идёт по реестру владения (`state.strip_out`), в режиме журнала DELETE: на выходе — ровно один файл,
    без -journal/-wal/-shm. Отказ — файла нет (вместе со спутниками); отказ базы — `DbFileError`, `OSError` —
    как есть."""
    target = str(path)
    try:
        kernel.copy_to(target)
    except FileExistsError:
        raise                                          # файл не наш: ни его, ни его спутников не трогаем
    except BaseException as e:
        _refused(target, e)
    try:
        con = sqlite3.connect(target)
        try:
            seam.strip_out(con)
            con.commit()
            # снимок уходит одним файлом: в режиме DELETE журнал после коммита не остаётся рядом
            con.execute("PRAGMA journal_mode = DELETE")
        finally:
            con.close()
    except BaseException as e:
        _refused(target, e)
    _remove(target, _SIDES)


def copy_file(src: str | Path, dst: str | Path) -> None:
    """Файл базы `src` — в новый файл `dst` (0600; есть — `FileExistsError`) как есть, без вычистки, в режиме
    журнала DELETE. `src` открывается только на чтение (`mode=ro`): его байты и время изменения не меняются — так
    результат восстановления берёт основу из живой базы остановленного агента. Отказ — файла нет; отказ базы —
    `DbFileError`."""
    source, target = str(src), str(dst)
    if not os.path.exists(source):
        raise DbFileError("нет файла базы")
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    try:
        con = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
        try:
            out = sqlite3.connect(target)
            try:
                con.backup(out)
                out.execute("PRAGMA journal_mode = DELETE")
            finally:
                out.close()
        finally:
            con.close()
    except BaseException as e:
        _refused(target, e)
    _remove(target, _SIDES)


class Ro:
    """Файл базы, открытый только на чтение: исполняет запросы вызывающего и читает ключи состояния. Закрывается
    выходом из `with` или `close()`; закрытый — каждый запрос `DbFileError`."""

    def __init__(self, con: sqlite3.Connection) -> None:
        self._con = con

    def __enter__(self) -> Ro:
        return self

    def __exit__(self, kind: type[BaseException] | None, value: BaseException | None,
                 tb: TracebackType | None) -> None:
        self.close()

    def close(self) -> None:
        self._con.close()

    def has(self, tables: tuple[str, ...]) -> bool:
        """Все таблицы есть в базе — по перечню таблиц самой базы."""
        marks = ", ".join("?" for _ in tables)
        try:
            row = self._con.execute(f"SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name IN ({marks})",
                                    tables).fetchone()
        except sqlite3.Error as e:
            raise DbFileError(str(e)) from e
        return int(row[0]) == len(set(tables))

    def rows(self, tables: tuple[str, ...], sql: str, args: tuple[object, ...] = ()) -> list[Row]:
        """Строки запроса по таблицам `tables`; какой-то из них в базе нет (модуля нет в сборке этой базы) —
        пусто, по перечню таблиц самой базы; прочие отказы базы — `DbFileError`."""
        if not self.has(tables):
            return []
        try:
            return list(self._con.execute(sql, args).fetchall())
        except sqlite3.Error as e:
            raise DbFileError(str(e)) from e

    def one(self, tables: tuple[str, ...], sql: str, args: tuple[object, ...] = ()) -> Row | None:
        got = self.rows(tables, sql, args)
        return got[0] if got else None

    def state_items(self) -> list[tuple[str, str, str, str]]:
        """Все ключи состояния базы: (таблица, ключ, значение, момент записи) — по таблицам состояния реестра,
        которые в базе есть; отказ базы — `DbFileError`."""
        out: list[tuple[str, str, str, str]] = []
        for t in seam.tables():
            for r in self.rows((t.name,), f"SELECT key, value, updated_at FROM {t.ref()}"):
                out.append((t.name, str(r[0]), str(r[1]), str(r[2])))
        return out

    def state(self, key: str) -> str:
        """Значение ключа состояния; ключа нет или база его не отдаёт — пусто."""
        try:
            return seam.get(self._con, key) or ""
        except sqlite3.Error:
            return ""


def open_ro(path: str | Path, *, probe: bool = True) -> Ro:
    """Файл базы только на чтение (`mode=ro`), читатель — контекстом (`with open_ro(…) as db`); `probe` —
    таблицы состояния читаются (не база или чужая схема — `DbFileError`). Нет файла — `DbFileError`."""
    target = str(path)
    if not os.path.exists(target):
        raise DbFileError("нет файла базы")
    try:
        con = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
    except sqlite3.Error as e:
        raise DbFileError(str(e)) from e
    con.row_factory = sqlite3.Row
    if probe:
        try:
            seam.probe(con)
        except sqlite3.Error as e:
            con.close()
            raise DbFileError(str(e)) from e
    return Ro(con)


__all__ = ["DbFileError", "Ro", "Row", "copy_file", "copy_out", "open_ro"]
