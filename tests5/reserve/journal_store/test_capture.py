"""Захват и запрет решений триггерами соединения по классам реестра.

Держатель пишет решение своим SQL — событие в журнале той же транзакцией; следующий получает отказ кодом ядра
(`kernel.WriteHeld`). Счётчик и местное не захватываются и не запрещаются никогда; секрет и история — только в сборке
гостя; хост — только у основы; общие строки — по условию `rows`.

Цена ошибки: решение без события — вторая сторона его не узнает, базы расходятся; событие, пережившее откат, —
вторая сторона применяет решение, которого нет; следующий, записавший решение мимо запрета, — два писателя, правка
пропадёт при следовании; запрет на счётчиках — опрос трафика следующего падает на каждом такте; закрытый ключ
устройства основы уезжает событием на второй сервер; гость не довозит основе ключи своих устройств и истории снятий;
строка, которая не общая для пары (`cli:root` второго сервера), уходит событием и становится чужим администратором.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.kernel import state as kstate
from awgbot.agent.kernel.errors import WriteHeld

from ._make import following, holding


def _tables(evs) -> list[str]:
    return [ev.t for ev in evs]


# ── держатель: решение — событие той же транзакцией ──────────────────────────

@pytest.mark.parametrize("sql,table", [
    ("INSERT INTO toy_dec (id, name) VALUES (1, 'a')", "toy_dec"),
    ("INSERT INTO toy_mask (id, reasons) VALUES (1, 3)", "toy_mask"),
    ("INSERT INTO toy_rows (id, provider, subject) VALUES (1, 'telegram', 's1')", "toy_rows"),
])
def test_a_decision_of_the_holder_is_an_event(main, sql, table):
    holding(main)
    start = main.store.last_i()
    main.write(sql)
    assert _tables(main.events(start)) == [table]


def test_the_event_rolls_back_together_with_its_decision(main):
    holding(main)
    start = main.store.last_i()
    with pytest.raises(RuntimeError):
        with main.kernel.tx(owner="toy") as cur:
            cur.execute("INSERT INTO toy_dec (name) VALUES ('gone')")
            raise RuntimeError("отказ после записи")
    assert main.rows("toy_dec") == [] and main.events(start) == (), "событие пережило откат решения"
    assert main.store.last_i() == start


def test_a_decision_state_key_is_captured_and_a_local_one_is_not(main):
    holding(main)
    start = main.store.last_i()
    main.write("INSERT INTO st_toy (key, value, updated_at) VALUES ('toy_mark', '1', '')")
    assert main.events(start) == (), "местный ключ состояния стал событием"
    main.write("INSERT INTO st_toy (key, value, updated_at) VALUES ('toy_choice', '1', '')")
    (ev,) = main.events(start)
    assert ev.t == kstate.WIRE, "событие ключа состояния несёт имя таблицы базы, а не имя состояния на проводе"
    assert json.loads(ev.k) == {"key": "toy_choice"}, ev


@pytest.mark.parametrize("sql", [
    "INSERT INTO toy_cnt (id, rx) VALUES (1, 10)",
    "INSERT INTO toy_loc (id, v) VALUES (1, 'x')",
    "INSERT INTO toy_rows (id, provider, subject) VALUES (1, 'cli', 'root')",
])
def test_counters_local_rows_and_rows_outside_the_shared_set_are_never_events(main, sql):
    holding(main)
    start = main.store.last_i()
    main.write(sql)
    assert main.events(start) == (), "незахватываемая запись стала событием"
    assert main.store.last_i() == start, "незахватываемая запись заняла номер"


# ── следующий: запрет кодом ядра ─────────────────────────────────────────────

@pytest.mark.parametrize("sql,table", [
    ("INSERT INTO toy_dec (id, name) VALUES (1, 'a')", "toy_dec"),
    ("INSERT INTO toy_mask (id, reasons) VALUES (1, 3)", "toy_mask"),
    ("INSERT INTO toy_rows (id, provider, subject) VALUES (1, 'telegram', 's1')", "toy_rows"),
])
def test_a_decision_of_the_follower_is_refused_with_write_held(main, sql, table):
    following(main)
    with pytest.raises(WriteHeld):
        main.write(sql)
    assert main.rows(table) == [], "отвергнутое решение легло в базу"


def test_the_follower_cannot_change_or_delete_a_decision_row_either(main):
    holding(main)
    main.write("INSERT INTO toy_dec (id, name) VALUES (1, 'a')")
    following(main)
    with pytest.raises(WriteHeld):
        main.write("UPDATE toy_dec SET name = 'b' WHERE id = 1")
    with pytest.raises(WriteHeld):
        main.write("DELETE FROM toy_dec WHERE id = 1")
    assert [r[1] for r in main.rows("toy_dec")] == ["a"]


def test_the_refusal_rolls_back_the_whole_transaction_with_its_counters(main):
    """Отказ откатывает всё внешнее: счётчик, записанный в той же транзакции до решения, тоже не остаётся."""
    following(main)
    with pytest.raises(WriteHeld):
        with main.kernel.tx(owner="toy") as cur:
            cur.execute("INSERT INTO toy_cnt (id, rx) VALUES (1, 5)")
            cur.execute("INSERT INTO toy_dec (name) VALUES ('x')")
    assert main.rows("toy_cnt") == [], "счётчик пережил отказ решения в той же транзакции"


def test_a_decision_state_key_is_refused_to_the_follower_and_a_local_one_is_written(main):
    following(main)
    main.write("INSERT INTO st_toy (key, value, updated_at) VALUES ('toy_mark', '1', '')")
    with pytest.raises(WriteHeld):
        main.write("INSERT INTO st_toy (key, value, updated_at) VALUES ('toy_choice', '1', '')")
    assert [r[0] for r in main.kernel.conn().execute("SELECT key FROM st_toy")] == ["toy_mark"]


@pytest.mark.parametrize("sql,table", [
    ("INSERT INTO toy_cnt (id, rx) VALUES (1, 10)", "toy_cnt"),
    ("INSERT INTO toy_loc (id, v) VALUES (1, 'x')", "toy_loc"),
    ("INSERT INTO toy_rows (id, provider, subject) VALUES (1, 'cli', 'root')", "toy_rows"),
])
def test_counters_local_rows_and_rows_outside_the_shared_set_are_written_by_the_follower(main, sql, table):
    following(main)
    main.write(sql)
    assert len(main.rows(table)) == 1, "незахватываемая запись следующего отвергнута"


def test_a_new_thread_connection_of_the_follower_is_refused_as_well(main):
    """Триггеры — на каждое соединение (`on_connect`): поток пула после перехода тоже получает отказ."""
    import threading

    following(main)
    got: list[BaseException | None] = []

    def run() -> None:
        try:
            main.write("INSERT INTO toy_dec (name) VALUES ('thread')")
            got.append(None)
        except BaseException as e:              # noqa: BLE001 — исход потока — в тест
            got.append(e)

    t = threading.Thread(target=run)
    t.start()
    t.join(30)
    assert got and isinstance(got[0], WriteHeld), got
    assert main.rows("toy_dec") == []


def test_the_triggers_never_reach_the_base_file(main):
    """Временные триггеры соединения: сторонний читатель файла базы их не видит, копия их не уносит."""
    import sqlite3

    following(main)
    con = sqlite3.connect(main.kernel.path)
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")]
    finally:
        con.close()
    assert names == [], f"триггеры журнала в файле базы: {names}"


# ── секрет и история — только у гостя; хост — только у основы ────────────────

def test_the_private_key_of_the_base_never_reaches_an_event(main):
    holding(main)
    start = main.store.last_i()
    main.write("INSERT INTO toy_sec (id, name, private_key) VALUES (1, 'dev', 'DUMMY-PRIVATE-KEY')")
    evs = main.events(start)
    assert _tables(evs) == ["toy_sec"], "строка решения без события"
    assert "DUMMY-PRIVATE-KEY" not in json.dumps([ev.c for ev in evs] + [ev.o for ev in evs]), "секрет основы в событии"
    main.write("UPDATE toy_sec SET private_key = 'DUMMY-OTHER' WHERE id = 1")
    assert len(main.events(start)) == 1, "правка одного секрета основы стала событием"


def test_the_guests_device_brings_its_private_key(guest):
    holding(guest)
    start = guest.store.last_i()
    guest.write("INSERT INTO toy_sec (id, name, private_key) VALUES (1, 'dev', 'DUMMY-PRIVATE-KEY')")
    (ev,) = guest.events(start)
    assert ev.c is not None and json.loads(ev.c).get("private_key") == "DUMMY-PRIVATE-KEY", ev
    guest.write("UPDATE toy_sec SET private_key = 'DUMMY-OTHER' WHERE id = 1")
    assert len(guest.events(start)) == 2, "правка секрета гостем не стала событием"


def test_history_is_captured_by_the_guest_only(main, guest):
    for j in (main, guest):
        holding(j)
    m0, g0 = main.store.last_i(), guest.store.last_i()
    main.write("INSERT INTO toy_hist (id, what, archived_at) VALUES (1, 'removed', '2026-11-19')")
    guest.write("INSERT INTO toy_hist (id, what, archived_at) VALUES (1, 'removed', '2026-11-19')")
    assert main.events(m0) == (), "история основы стала событием"
    assert _tables(guest.events(g0)) == ["toy_hist"], "история гостя не довезена"


def test_host_facts_are_captured_at_the_base_only(main, guest):
    for j in (main, guest):
        holding(j)
    m0, g0 = main.store.last_i(), guest.store.last_i()
    main.write("INSERT INTO toy_host (id, label) VALUES (1, 'h')")
    guest.write("INSERT INTO toy_host (id, label) VALUES (1, 'h')")
    assert _tables(main.events(m0)) == ["toy_host"], "факт хоста основы не захвачен"
    assert guest.events(g0) == (), "гость отправил данные хоста резерва"
