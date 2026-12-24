"""Служебные отметки и сама база: запись и чтение, создание, права, отказ чужому файлу."""
from __future__ import annotations

import hashlib
import os
import sqlite3
import stat

import pytest

from awgbot.bot.place import Place
from awgbot.bot.store import DEFAULT_DIR, FILE, KIND, Refused, meta, nav, open_store, schema, where
from awgbot.bot.store.db import open_db
from awgbot.proto import owners


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path / "ui")
    yield d
    d.close()


def _mode(p) -> int:
    return stat.S_IMODE(os.stat(p).st_mode)


def _print(p) -> tuple[bytes, int]:
    st = os.stat(p)
    return hashlib.sha256(p.read_bytes()).digest(), st.st_mtime_ns


def test_zone_and_display_print_start_unknown_and_are_written(db):
    assert meta.zone(db) is None and meta.display_print(db) is None
    meta.set_zone(db, "Europe/Moscow")
    meta.set_display_print(db, "DUMMY-print-1")
    assert meta.zone(db) == "Europe/Moscow" and meta.display_print(db) == "DUMMY-print-1"
    meta.set_zone(db, "UTC")
    meta.set_display_print(db, "DUMMY-print-2")
    assert meta.zone(db) == "UTC" and meta.display_print(db) == "DUMMY-print-2"


def test_marks_survive_reopening(tmp_path):
    d = open_store(tmp_path)
    meta.set_zone(d, "Asia/Yekaterinburg")
    meta.set_display_print(d, "DUMMY")
    d.close()
    d = open_store(tmp_path)
    try:
        assert meta.zone(d) == "Asia/Yekaterinburg" and meta.display_print(d) == "DUMMY"
    finally:
        d.close()


def test_absent_base_and_directory_are_created_with_kind_mark(tmp_path):
    root = tmp_path / "a" / "b"
    d = open_store(root)
    d.close()
    path = root / FILE
    assert path.is_file()
    con = sqlite3.connect(path)
    try:
        assert con.execute("SELECT value FROM ui_meta WHERE key = 'kind'").fetchone() == (KIND,)
    finally:
        con.close()
    assert KIND == "awg-bot-ui/2"


def test_file_is_0600_and_directory_0700(tmp_path):
    root = tmp_path / "ui"
    old = os.umask(0)
    try:
        open_store(root).close()
    finally:
        os.umask(old)
    assert _mode(root / FILE) == 0o600 and _mode(root) == 0o700


def test_loose_modes_of_own_base_are_tightened(tmp_path):
    root = tmp_path / "ui"
    open_store(root).close()
    root.chmod(0o755)
    (root / FILE).chmod(0o644)
    open_store(root).close()
    assert _mode(root / FILE) == 0o600 and _mode(root) == 0o700


def test_empty_file_is_taken_as_own_new_base(tmp_path):
    (tmp_path / FILE).write_bytes(b"")
    d = open_store(tmp_path)
    try:
        assert nav.touch(d, Place(1), 2) is None
    finally:
        d.close()


def _foreign_text(path):
    path.write_bytes(b"not a base at all\n" * 300)


def _foreign_tables(path):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE ui_state (chat_id INTEGER PRIMARY KEY, nav_message_id INTEGER)")
    con.execute("INSERT INTO ui_state VALUES (1, 2)")
    con.commit()
    con.close()


def _other_kind(path):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE ui_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    con.execute("INSERT INTO ui_meta VALUES ('kind', 'awg-bot-ui/1')")
    con.commit()
    con.close()


def _no_mark(path):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE ui_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    con.execute("INSERT INTO ui_meta VALUES ('zone', 'UTC')")
    con.commit()
    con.close()


@pytest.mark.parametrize("make, found", [
    (_foreign_tables, None), (_other_kind, "awg-bot-ui/1"), (_no_mark, None)])
def test_foreign_file_is_refused_and_left_untouched(tmp_path, make, found):
    path = tmp_path / FILE
    make(path)
    path.chmod(0o644)
    before = _print(path)
    with pytest.raises(Refused) as e:
        open_store(tmp_path)
    assert (e.value.why, e.value.found, e.value.path) == ("foreign", found, path)
    assert _print(path) == before and _mode(path) == 0o644
    assert sorted(p.name for p in tmp_path.iterdir()) == [FILE]


def test_tables_of_a_new_store_module_join_a_marked_base(tmp_path):
    """Таблица, дописанная в схему позже, досоздаётся в уже размеченной базе, вид прежний."""
    open_store(tmp_path).close()
    d = open_db(tmp_path, (*schema.DDL, "CREATE TABLE IF NOT EXISTS ui_later (k INTEGER PRIMARY KEY)"))
    try:
        with d.tx() as cur:
            cur.execute("INSERT INTO ui_later VALUES (1)")
        with d.read() as cur:
            assert cur.execute("SELECT value FROM ui_meta WHERE key = 'kind'").fetchone() == (KIND,)
    finally:
        d.close()


def test_data_directory_comes_from_the_unit_or_the_registry():
    assert where({"STATE_DIRECTORY": "/var/lib/x"}).as_posix() == "/var/lib/x"
    assert where({"STATE_DIRECTORY": "/var/lib/x:/var/lib/y"}).as_posix() == "/var/lib/x"
    assert where({}) == DEFAULT_DIR and where({"STATE_DIRECTORY": ""}) == DEFAULT_DIR
    files = {r.name: r.owner for r in owners.load().records if r.kind == "file"}
    assert files.get((DEFAULT_DIR / FILE).as_posix()) == "bot"


def test_a_file_that_is_not_a_base_is_put_aside_and_a_clean_base_starts(tmp_path, caplog):
    path = tmp_path / FILE
    _foreign_text(path)
    (tmp_path / (FILE + "-wal")).write_bytes(b"old wal")
    before = _print(path)
    d = open_store(tmp_path, now=lambda: 86400.0 * 365)
    try:
        assert meta.zone(d) is None
    finally:
        d.close()
    aside = tmp_path / f"{FILE}.broken-19710101000000"
    assert _print(aside) == before, "отложен как есть, переименованием"
    wal = tmp_path / (FILE + "-wal")
    assert not wal.exists() or wal.read_bytes() != b"old wal", "чужой журнал при новой базе не остался"
    assert aside.name in caplog.text
    open_store(tmp_path).close()                                 # новая база — своя


def test_a_base_that_cannot_be_opened_is_refused_as_io_and_left_alone(tmp_path):
    (tmp_path / FILE).mkdir()
    with pytest.raises(Refused) as e:
        open_store(tmp_path)
    assert e.value.why == "io" and e.value.found
    assert sorted(p.name for p in tmp_path.iterdir()) == [FILE] and (tmp_path / FILE).is_dir()


def test_the_gateways_mark_is_no_until_written_and_survives_reopening(tmp_path):
    d = open_store(tmp_path)
    try:
        assert meta.gateways(d) is False, "признака ещё не было — шлюзов нет"
        meta.set_gateways(d, True)
        assert meta.gateways(d) is True
        meta.set_gateways(d, False)
        assert meta.gateways(d) is False
        meta.set_gateways(d, True)
    finally:
        d.close()
    d = open_store(tmp_path)
    try:
        assert meta.gateways(d) is True and meta.zone(d) is None, "признак — своим ключом, пояс не тронут"
    finally:
        d.close()
