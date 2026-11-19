"""Реплика базы (`Package.replica`): согласованный снимок, очищенный циклом по реестру владения, и отметки журнала
той же копии.

Цена ошибки: таблица о живом процессе (очередь событий, журнал, строки автоматов) в реплике — гость основы стартует с
чужими действиями и событиями; история или колонка-секрет в реплике — закрытые ключи устройств и прошлое
пользователей у второго сервера; данные хоста без обрезки — гость поднимает подсети и метки чужой сети; строки не из
`rows` — у гостя чужие привязки; ключ состояния резерва в реплике — ключи пары и ящики у второго сервера; очистка,
задевшая живую базу, — основа теряет свои секреты и журнал; отметки журнала не той копии — второй сервер считает
учтёнными события, которых в снимке нет, или применяет их второй раз.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.journal.store.model import SnapMarks
from tests5.reserve.package import _make as M
from tests5.reserve.package._make import SECRET_COL


def seed(rig: M.Rig) -> None:
    rig.write("INSERT INTO toy_dec(name) VALUES ('Alpha')")
    rig.write("INSERT INTO toy_out(v) VALUES ('live')")
    rig.write("INSERT INTO toy_hist(what, archived_at) VALUES ('old', '2026-01-01T00:00:00+03:00')")
    rig.write("INSERT INTO toy_sec(name, private_key) VALUES ('phone', ?)", (SECRET_COL,))
    rig.write("INSERT INTO toy_trim(name, label, mode) VALUES ('lan', 'DUMMY-lan-label', 3)")
    rig.write("INSERT INTO toy_rows(provider, subject) VALUES ('telegram', 's1'), ('email', 's2')")
    rig.write("INSERT INTO st_toy(key, value, updated_at) VALUES ('toy_choice', '1', 'x'), ('toy_mark', '2', 'x')")
    state = State(rig.kernel, "st_reserve", owner="reserve", strict=True, clock=rig.clock.clock)
    state.put("rsv_keys", "DUMMY-pair-keys")
    state.put("move_notified", "DUMMY-episode")


def rows(conn: sqlite3.Connection, sql: str) -> list[tuple[object, ...]]:
    return [tuple(r) for r in conn.execute(sql)]


@pytest.fixture
def seeded(a) -> M.Rig:
    seed(a)
    return a


@pytest.fixture
def rep(seeded, tmp_path) -> sqlite3.Connection:
    raw, marks = seeded.package.replica()
    assert marks is None, "отметки журнала без просьбы"
    return M.replica_db(tmp_path, raw)


def test_decisions_travel_as_they_are(rep):
    assert rows(rep, "SELECT name FROM toy_dec") == [("Alpha",)], "решения основы не доехали в реплике"


def test_tables_that_stay_home_are_wiped(seeded, rep):
    present = M.tables(rep)
    out = [r.name for r in seeded.registry.records
           if r.kind == "db" and isinstance(r.data.get("replica"), dict) and r.data["replica"].get("pkg") == "out"]
    assert "toy_out" in out
    for name in out:
        if name in present:
            assert rows(rep, f"SELECT count(*) FROM {name}") == [(0,)], f"таблица {name} уехала в реплике"


def test_histories_are_wiped(rep):
    assert rows(rep, "SELECT count(*) FROM toy_hist") == [(0,)], "история уехала в реплике"


def test_secret_columns_are_emptied_and_trimmed_columns_get_the_registry_value(rep):
    assert rows(rep, "SELECT name, private_key FROM toy_sec") == [("phone", "")], "закрытый ключ уехал в реплике"
    assert rows(rep, "SELECT name, label, mode FROM toy_trim") == [("lan", "", 0)], \
        "данные хоста не обрезаны значением реестра"


def test_a_secret_column_without_a_registry_value_is_null_or_empty_when_it_must_not_be_null(seeded, tmp_path):
    seeded.write("INSERT INTO toy_key(name, token, code) VALUES ('box', 'DUMMY-token', 'DUMMY-code')")
    raw, _ = seeded.package.replica()
    conn = M.replica_db(tmp_path, raw, "key.db")
    assert rows(conn, "SELECT name, token, code FROM toy_key") == [("box", None, "")], \
        "секрет без значения реестра не обнулён (NULL, у колонки NOT NULL — пустая строка)"


def test_rows_outside_the_shared_ones_are_dropped(rep):
    assert rows(rep, "SELECT provider, subject FROM toy_rows") == [("telegram", "s1")], "в реплике строки не из `rows`"


def test_only_state_keys_marked_for_the_replica_travel(rep):
    assert rows(rep, "SELECT key FROM st_toy") == [("toy_choice",)], "ключ состояния вне `replica = in` уехал"
    assert rows(rep, "SELECT key FROM st_reserve") == [("move_notified",)], \
        "ключи резерва (`rsv_*` — никогда) уехали в реплике"


def test_the_replica_has_no_secret_bytes_at_all(seeded):
    raw, _ = seeded.package.replica()
    for s in (SECRET_COL, "DUMMY-pair-keys", "DUMMY-lan-label"):
        assert s.encode() not in raw, f"в байтах реплики остался {s!r} (свободные страницы базы)"


def test_the_live_base_is_untouched(seeded):
    seeded.package.replica()
    seeded.package.replica()                          # второй раз — тоже можно
    conn = seeded.kernel.conn()
    assert rows(conn, "SELECT private_key FROM toy_sec") == [(SECRET_COL,)], "очистка реплики задела живую базу"
    assert rows(conn, "SELECT v FROM toy_out") == [("live",)]
    assert rows(conn, "SELECT count(*) FROM toy_hist") == [(1,)]
    assert rows(conn, "SELECT count(*) FROM toy_rows") == [(2,)]


def test_with_the_journal_the_marks_are_those_of_the_same_copy(aj, tmp_path):
    seed(aj)
    raw, marks = aj.package.replica(marks=True)
    assert isinstance(marks, SnapMarks), "отметки журнала не отданы"
    meta = aj.journal.meta()
    assert (marks.line, marks.e, marks.i) == (aj.journal.line(), meta.epoch, aj.journal.last_i()), \
        "отметки снимка не того журнала"
    assert marks.i > 0, "решения стенда захвачены журналом, а отметка — ноль"
    conn = M.replica_db(tmp_path, raw)
    assert rows(conn, "SELECT name FROM toy_dec") == [("Alpha",)]
    if "jrn_events" in M.tables(conn):
        assert rows(conn, "SELECT count(*) FROM jrn_events") == [(0,)], "события журнала уехали в реплике"
