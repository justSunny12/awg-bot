"""Чтение базы 4.2.0 программой переноса: один снимок, последние записи из журнала, ни байта рядом с базой.

Цена ошибки: прочитанный без журнала файл — это база на час раньше: пропали бы люди, заведённые последними;
пустая база вместо отсутствующей — перенос «нуля» пользователей без единого отказа.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
from pathlib import Path

import pytest

from awgbot.upgrade42.errors import SourceError
from awgbot.upgrade42.source.db import Base

STATE = ("key", "value")


def _tree(where: Path) -> dict[str, tuple[bytes, int]]:
    return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in where.iterdir()}


def _state(path: Path) -> dict[str, object]:
    with Base(path) as base:
        return {str(r["key"]): r["value"] for r in base.rows("server_state", STATE)}


@pytest.fixture
def writer(base420):
    """Бот 4.2.0, который ещё работает: соединение в режиме WAL с записью, не дошедшей до файла базы."""
    path = base420("users")
    con = sqlite3.connect(path, isolation_level=None)
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("PRAGMA wal_autocheckpoint = 0")
    con.execute("INSERT INTO server_state (key, value) VALUES ('zz_last', 'in the log')")
    yield path, con
    con.close()


def test_a_stopped_base_is_read_and_nothing_appears_beside_it(base420):
    path = base420("users")
    was = _tree(path.parent)
    assert _state(path)
    assert _tree(path.parent) == was


def test_a_base_cleanly_closed_in_wal_mode_leaves_no_journal_behind(writer):
    path, con = writer
    con.close()
    was = _tree(path.parent)
    assert set(was) == {"bot.db"}, "закрытие последнего соединения журнал убирает"
    assert _state(path)["zz_last"] == "in the log"
    assert _tree(path.parent) == was


def test_the_last_records_come_from_the_log(writer):
    path, _con = writer
    assert b"zz_last" not in path.read_bytes(), "запись дошла до файла — проверять нечего"
    assert _state(path)["zz_last"] == "in the log"


def test_a_log_left_by_a_killed_bot_is_read(writer, tmp_path):
    path, _con = writer
    dead = tmp_path / "dead"
    dead.mkdir()
    for end in ("", "-wal"):
        shutil.copy(f"{path}{end}", dead / f"bot.db{end}")
    was = _tree(dead)
    assert _state(dead / "bot.db")["zz_last"] == "in the log"
    assert {n: was[n] for n in was} == {n: v for n, v in _tree(dead).items() if n in was}


def test_one_reading_sees_one_moment(writer):
    path, con = writer
    with Base(path) as base:
        con.execute("DELETE FROM server_state WHERE key = 'zz_last'")
        assert any(r["key"] == "zz_last" for r in base.rows("server_state", STATE)), "чтение увидело чужую запись"


def test_a_missing_base_is_a_refusal_and_is_not_created(tmp_path):
    with pytest.raises(SourceError) as e:
        Base(tmp_path / "bot.db")
    assert e.value.why == "missing" and not list(tmp_path.iterdir())


@pytest.mark.parametrize("body, why", [(b"", "empty"), (b"not a base " * 100, "unreadable")])
def test_an_empty_file_and_a_foreign_file_are_refusals(tmp_path, body, why):
    path = tmp_path / "bot.db"
    path.write_bytes(body)
    with pytest.raises(SourceError) as e:
        Base(path)
    assert e.value.why == why


def test_a_base_changed_while_it_was_read_is_a_refusal(base420, edit):
    path = base420("clean")
    with pytest.raises(SourceError) as e, Base(path) as base:
        list(base.rows("server_state", STATE))
        edit(path, "INSERT INTO server_state (key, value) VALUES ('zz', '1')")
    assert e.value.why == "changed"


def test_a_log_that_appeared_while_it_was_read_is_a_refusal(base420):
    path = base420("clean")
    with pytest.raises(SourceError) as e, Base(path):
        Path(f"{path}-wal").write_bytes(b"")
    assert e.value.why == "changed"


def test_an_error_inside_the_reading_is_not_replaced(base420):
    path = base420("clean")
    with pytest.raises(KeyError), Base(path):
        os.utime(path, (1, 1))
        raise KeyError("своя")


def test_a_base_behind_a_link_is_a_refusal(writer, tmp_path):
    """Журнал лежит рядом с настоящим файлом: рядом со ссылкой его не видно, и последние записи пропали бы молча."""
    path, _con = writer
    link = tmp_path / "link.db"
    link.symlink_to(path)
    with pytest.raises(SourceError) as e:
        Base(link)
    assert (e.value.why, e.value.code) == ("unreadable", "link")


def test_a_path_with_uri_signs_is_the_same_path(base420, tmp_path):
    odd = tmp_path / "a?mode=rw#b%20c"
    odd.mkdir()
    path = Path(shutil.copy(base420("clean"), odd / "bot.db"))
    assert _state(path)


def test_the_refusal_does_not_quote_the_data(base420, edit):
    path = base420("clean")
    edit(path, "INSERT INTO server_state (key, value) VALUES ('zz', CAST(X'44554D4D59FF' AS TEXT))")
    with pytest.raises(SourceError) as e:
        _state(path)
    assert "DUMMY" not in f"{e.value!s}{e.value!r}{e.value.code}"
    assert e.value.what == "server_state" and e.value.__cause__ is None and e.value.__suppress_context__


def test_rows_come_by_name_whatever_the_order_of_columns(tmp_path):
    path = tmp_path / "bot.db"
    with sqlite3.connect(path) as con:
        con.executescript("CREATE TABLE server_state (value TEXT, key TEXT); INSERT INTO server_state VALUES ('v', 'k');")
    con.close()
    assert _state(path) == {"k": "v"}
    with Base(path) as base:
        assert list(base.rows("server_state", ("value", "key"))) == [{"key": "k", "value": "v"}]


def test_the_counters_are_those_of_the_base(base420):
    path = base420("users")
    with Base(path) as base:
        ids = [r["id"] for r in base.rows("devices", ("id",))]
        assert base.sequences()["devices"] >= max(ids)


def test_a_base_that_breaks_its_own_rules_is_not_whole(tmp_path, edit):
    path = tmp_path / "odd.db"
    edit(path, "CREATE TABLE a (id INTEGER PRIMARY KEY, x)", "CREATE TABLE b (a_id REFERENCES a(id))", "INSERT INTO a VALUES (1, NULL)")
    with Base(path) as base:
        assert base.sound() == (True, (), 0) and base.filled() == {"a"}
    edit(path, "INSERT INTO b VALUES (7)", "PRAGMA user_version = 3", "PRAGMA writable_schema = ON",
         "UPDATE sqlite_master SET sql = 'CREATE TABLE a (id INTEGER PRIMARY KEY, x NOT NULL)' WHERE name = 'a'")
    with Base(path) as base:
        assert base.sound() == (False, ("b",), 3)


def test_a_copy_is_the_moment_of_the_reading(tmp_path, base420, edit, ask):
    old, new = base420("users"), tmp_path / "copy.db"
    edit(old, "PRAGMA journal_mode = WAL")
    con = sqlite3.connect(old)                             # работающий бот: журнал рядом
    con.execute("UPDATE clients SET name = 'до'")
    con.commit()
    with Base(old) as base:
        con.execute("UPDATE clients SET name = 'после'")
        con.commit()
        base.copy(new)
        with pytest.raises(SourceError):
            base.copy(new)
    con.close()
    assert ask(new, "SELECT DISTINCT name FROM clients") == [("до",)]
    assert new.stat().st_mode & 0o777 == 0o600 and not list(tmp_path.glob("copy.db-*"))
