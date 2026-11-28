"""Файлы базы целиком (`kernel/wholedb.py`): снимок рабочей базы с вычисткой и чтение файла базы только на чтение.

Цена ошибки: в копию уезжает то, что о живом процессе (очередь событий, отметки снятых копий), или рядом с
файлом снимка остаётся журнал — и в архив ложится не та база; снимок, оборвавшийся посреди, оставляет файлы в
каталоге копий; чтение базы копии пишет в неё или держит её открытой; сломанная схема читается как «пусто».
"""
from __future__ import annotations

import os
import sqlite3
import stat
from pathlib import Path

import pytest

from awgbot.agent.kernel import state, wholedb
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.errors import DbFileError
from awgbot.proto import owners

SIDES = ("-journal", "-wal", "-shm")


def _out_table() -> str:
    return owners.load().tables(backup="out")[0]


@pytest.fixture
def k(tmp_path):
    """Рабочая база: таблицы состояния, ключ, который в копию идёт, ключ и таблица, которые не идут."""
    path = tmp_path / "work.db"
    con = sqlite3.connect(path)
    for t in state.tables():
        con.execute(f"CREATE TABLE {t.name} (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
    con.execute(f"CREATE TABLE {_out_table()} (x INTEGER)")
    con.execute(f"INSERT INTO {_out_table()} VALUES (1)")
    state.put(con, "db_line", "DUMMY-line")
    state.put(con, "backup_prints", "{}")
    con.commit()
    con.close()
    kernel = Kernel(path, busy_timeout_ms=50)
    yield kernel
    kernel.close()


def _left(target: Path) -> list[str]:
    return [s for s in ("", *SIDES) if os.path.exists(str(target) + s)]


# ── снимок ───────────────────────────────────────────────────────────────────

def test_the_snapshot_is_one_file_for_the_owner_stripped_by_the_registry(k, tmp_path):
    target = tmp_path / "snap.db"
    wholedb.copy_out(k, target)
    assert _left(target) == [""], "рядом со снимком остались спутники"
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o600, "снимок базы читается не только владельцем"
    con = sqlite3.connect(target)
    try:
        assert con.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    finally:
        con.close()
    with wholedb.open_ro(target) as db:
        assert db.state("db_line") == "DUMMY-line"
        assert db.state("backup_prints") == "", "ключ, который в копию не идёт, остался"
        row = db.one((_out_table(),), f"SELECT COUNT(*) FROM {_out_table()}")
        assert row is not None and row[0] == 0, "таблица, которая в копию не идёт, не вычищена"
    assert _left(target) == [""], "чтение снимка оставило спутников"


def test_the_snapshot_onto_an_existing_file_leaves_it_alone(k, tmp_path):
    target = tmp_path / "snap.db"
    target.write_bytes(b"DUMMY")
    with pytest.raises(FileExistsError):
        wholedb.copy_out(k, target)
    assert target.read_bytes() == b"DUMMY"


def test_a_refusal_of_the_base_while_copying_leaves_no_files(k, tmp_path, monkeypatch):
    target = tmp_path / "snap.db"

    def half(path):
        for s in ("", "-journal"):
            Path(str(path) + s).write_bytes(b"DUMMY")
        raise sqlite3.OperationalError("DUMMY: disk I/O error")
    monkeypatch.setattr(k, "copy_to", half)
    with pytest.raises(DbFileError) as e:
        wholedb.copy_out(k, target)
    assert isinstance(e.value.__cause__, sqlite3.OperationalError)
    assert _left(target) == []


def test_a_refusal_while_stripping_leaves_no_files(k, tmp_path, monkeypatch):
    target = tmp_path / "snap.db"

    def refuse(con):
        raise sqlite3.OperationalError("DUMMY: database is locked")
    monkeypatch.setattr(state, "strip_out", refuse)
    with pytest.raises(DbFileError):
        wholedb.copy_out(k, target)
    assert _left(target) == []


def test_a_refusal_of_the_disk_passes_as_it_is(k, tmp_path, monkeypatch):
    target = tmp_path / "snap.db"

    def full(path):
        raise OSError(28, "DUMMY: no space left on device")
    monkeypatch.setattr(k, "copy_to", full)
    with pytest.raises(OSError) as e:
        wholedb.copy_out(k, target)
    assert not isinstance(e.value, DbFileError) and e.value.errno == 28
    assert _left(target) == []


# ── чтение только на чтение ─────────────────────────────────────────────────

def _file(path: Path, *sql: str) -> Path:
    con = sqlite3.connect(path)
    for one in sql:
        con.execute(one)
    con.commit()
    con.close()
    return path


def test_no_file_is_a_refusal_and_no_file_appears(tmp_path):
    target = tmp_path / "none.db"
    for probe in (True, False):
        with pytest.raises(DbFileError):
            wholedb.open_ro(target, probe=probe)
    assert not target.exists()


def test_not_a_base_is_a_refusal(tmp_path):
    target = tmp_path / "junk.db"
    target.write_bytes(b"DUMMY" * 400)
    with pytest.raises(DbFileError):
        wholedb.open_ro(target)
    with wholedb.open_ro(target, probe=False) as db, pytest.raises(DbFileError):
        db.has(("clients",))


def test_a_foreign_schema_is_refused_by_the_probe_and_read_without_it(tmp_path):
    target = _file(tmp_path / "foreign.db", "CREATE TABLE x (key TEXT, v TEXT)", "INSERT INTO x VALUES ('a', 'b')")
    with pytest.raises(DbFileError):
        wholedb.open_ro(target)
    with wholedb.open_ro(target, probe=False) as db:
        assert db.has(("x",)) and not db.has(("x", "y"))
        row = db.one(("x",), "SELECT key, v FROM x WHERE key = ?", ("a",))
        assert row is not None and (row["key"], row[1]) == ("a", "b")
        assert db.state("db_line") == "", "ключ без таблицы состояния — не пусто"


def test_a_missing_table_is_empty_and_other_refusals_are_raised(tmp_path):
    target = _file(tmp_path / "a.db", "CREATE TABLE x (key TEXT)")
    with wholedb.open_ro(target, probe=False) as db:
        assert db.rows(("x", "y"), "SELECT * FROM y") == []
        assert db.one(("y",), "SELECT * FROM y") is None
        with pytest.raises(DbFileError):
            db.rows(("x",), "SELECT nope FROM x")


def test_the_reader_does_not_write(tmp_path):
    target = _file(tmp_path / "a.db", "CREATE TABLE x (key TEXT)")
    before = target.read_bytes()
    with wholedb.open_ro(target, probe=False) as db, pytest.raises(DbFileError):
        db.rows(("x",), "INSERT INTO x VALUES ('a')")
    assert target.read_bytes() == before


def test_the_reader_is_closed_on_exit(tmp_path):
    target = _file(tmp_path / "a.db", "CREATE TABLE x (key TEXT)")
    with wholedb.open_ro(target, probe=False) as db:
        assert db.has(("x",))
    with pytest.raises(DbFileError):
        db.has(("x",))
