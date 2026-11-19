"""Захват и запрет по классам — свойства, которые держали прежние выпуски: запись того же значения, правка одной
колонки секрета, истории или хоста у следующего, история гостя только дописками.

Цена ошибки: запись того же значения, принятая за решение, — сохранение формы без правки падает у следующего и
шлёт пустые события у держателя; правка одного закрытого ключа следующим мимо запрета — ключ устройства расходится
с держателем; запрет на истории или данных хоста — чистка истории и учёт слотов у следующего падают на каждом
такте; правка или чистка истории гостя, уехавшая событием, — основа теряет свои записи истории или получает чужие
номера строк.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.kernel.errors import WriteHeld

from ._make import Jst, following, holding


def _seed(j: Jst) -> None:
    """Строки каждого класса, пока база держатель."""
    j.write("INSERT INTO toy_dec (id, name) VALUES (1, 'a')")
    j.write("INSERT INTO toy_sec (id, name, private_key) VALUES (1, 'dev', 'DUMMY-PRIVATE-KEY')")
    j.write("INSERT INTO toy_hist (id, what, archived_at) VALUES (1, 'removed', '2026-11-19')")
    j.write("INSERT INTO toy_host (id, label) VALUES (1, 'h')")
    j.write("INSERT INTO st_toy (key, value, updated_at) VALUES ('toy_choice', '1', '')")


# ── запись того же значения ──────────────────────────────────────────────────

SAME = (
    "UPDATE toy_dec SET name = name WHERE id = 1",
    "UPDATE toy_sec SET private_key = private_key, name = name WHERE id = 1",
    "UPDATE st_toy SET value = value WHERE key = 'toy_choice'",
)


@pytest.mark.parametrize("sql", SAME)
def test_writing_the_same_value_is_no_event_at_the_holder(main, sql):
    holding(main)
    _seed(main)
    start = main.store.last_i()
    main.write(sql)
    assert main.events(start) == (), "запись того же значения стала событием"
    assert main.store.last_i() == start


@pytest.mark.parametrize("sql", SAME)
def test_writing_the_same_value_is_not_refused_to_the_follower(main, sql):
    holding(main)
    _seed(main)
    following(main)
    main.write(sql)


# ── одна колонка секрета, истории или хоста у следующего ─────────────────────

@pytest.mark.parametrize("build", ["main", "guest"])
def test_changing_only_the_secret_column_is_refused_to_the_follower(request, build):
    j: Jst = request.getfixturevalue(build)
    holding(j)
    _seed(j)
    following(j)
    with pytest.raises(WriteHeld):
        j.write("UPDATE toy_sec SET private_key = 'DUMMY-OTHER' WHERE id = 1")
    assert [r[2] for r in j.rows("toy_sec")] == ["DUMMY-PRIVATE-KEY"], "закрытый ключ сменён мимо запрета"


@pytest.mark.parametrize("build", ["main", "guest"])
@pytest.mark.parametrize("sql,table", [
    ("INSERT INTO toy_hist (id, what, archived_at) VALUES (2, 'x', '2026-11-19')", "toy_hist"),
    ("UPDATE toy_hist SET what = 'y' WHERE id = 1", "toy_hist"),
    ("DELETE FROM toy_hist WHERE id = 1", "toy_hist"),
    ("INSERT INTO toy_host (id, label) VALUES (2, 'h2')", "toy_host"),
    ("UPDATE toy_host SET label = 'other' WHERE id = 1", "toy_host"),
    ("DELETE FROM toy_host WHERE id = 1", "toy_host"),
])
def test_history_and_host_rows_are_written_by_the_follower(request, build, sql, table):
    j: Jst = request.getfixturevalue(build)
    holding(j)
    _seed(j)
    following(j)
    before = j.rows(table)
    j.write(sql)
    assert j.rows(table) != before, "запись истории или данных хоста у следующего не легла"


# ── история гостя — только дописками ─────────────────────────────────────────

def test_the_guests_history_is_an_insert_without_its_row_number(guest):
    holding(guest)
    start = guest.store.last_i()
    guest.write("INSERT INTO toy_hist (id, what, archived_at) VALUES (7, 'removed', '2026-11-19')")
    (ev,) = guest.events(start)
    assert (ev.t, ev.op) == ("toy_hist", "I"), ev
    assert json.loads(ev.k) == {}, "дописка истории несёт свой номер строки"
    got = json.loads(ev.c or "{}")
    assert got == {"what": "removed", "archived_at": "2026-11-19"}, got


@pytest.mark.parametrize("sql", [
    "UPDATE toy_hist SET what = 'changed' WHERE id = 1",
    "DELETE FROM toy_hist WHERE id = 1",
])
def test_a_change_or_a_purge_of_the_guests_history_is_no_event(guest, sql):
    """Чистка истории по сроку — своя у каждой стороны."""
    holding(guest)
    guest.write("INSERT INTO toy_hist (id, what, archived_at) VALUES (1, 'removed', '2026-11-19')")
    start = guest.store.last_i()
    guest.write(sql)
    assert guest.events(start) == (), "правка или чистка истории гостя ушла событием"
