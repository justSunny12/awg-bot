"""Служебные сообщения чата: добавить, убрать одно, забрать все — атомарно и с переживанием перезапуска."""
from __future__ import annotations

import sqlite3
import threading

import pytest

from awgbot.bot.place import Place
from awgbot.bot.store import content, open_store


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path / "ui")
    yield d
    d.close()


def test_add_keeps_order_without_repeats_and_pop_takes_all(db):
    for m in (5, 3, 5, 9):
        content.add(db, Place(7), m)
    assert content.pop(db, Place(7)) == [5, 3, 9]
    assert content.pop(db, Place(7)) == []


def test_a_repeat_add_keeps_the_issued_mark_and_the_order(db):
    content.add(db, Place(7), 5, issued=100)
    content.add(db, Place(7), 6)
    content.add(db, Place(7), 5)
    content.add(db, Place(7), 6, issued=100)
    assert content.take_keys(db, Place(7), 9) == [5, 6]
    content.add(db, Place(7), 8)
    content.add(db, Place(7), 9)
    content.add(db, Place(7), 8, issued=100)
    assert content.pop(db, Place(7)) == [8, 9]


def test_remove_forgets_one_and_absent_is_quiet(db):
    for m in (5, 3, 9):
        content.add(db, Place(7), m)
    content.remove(db, 7, 3)
    content.remove(db, 7, 404)
    content.remove(db, 8, 5)
    assert content.pop(db, Place(7)) == [5, 9]


def test_chats_are_apart(db):
    content.add(db, Place(1), 5)
    content.add(db, Place(2), 6)
    assert content.pop(db, Place(1)) == [5] and content.pop(db, Place(2)) == [6]


def test_pop_that_fails_to_clear_leaves_the_list_whole(db):
    """Забрать и очистить — одной транзакцией: не очистилось — список цел, отданного нет."""
    for m in (5, 6):
        content.add(db, Place(7), m)
    with db.tx() as cur:
        cur.execute("CREATE TRIGGER keep BEFORE DELETE ON ui_content BEGIN SELECT RAISE(ABORT, 'no'); END")
    with pytest.raises(sqlite3.IntegrityError):
        content.pop(db, Place(7))
    with db.tx() as cur:
        cur.execute("DROP TRIGGER keep")
    assert content.pop(db, Place(7)) == [5, 6]


def test_adds_racing_a_pop_are_taken_once_or_kept(db):
    """Выдача сообщений разом с уборкой: каждое либо забрано ровно одной уборкой, либо осталось."""
    taken: list[int] = []
    gate = threading.Barrier(5)

    def give(start: int) -> None:
        gate.wait()
        for m in range(start, start + 50):
            content.add(db, Place(7), m)

    def sweep() -> None:
        gate.wait()
        for _ in range(30):
            taken.extend(content.pop(db, Place(7)))

    threads = [threading.Thread(target=give, args=(k * 1000,)) for k in range(4)]
    threads.append(threading.Thread(target=sweep))
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    rest = content.pop(db, Place(7))
    every = taken + rest
    assert len(every) == len(set(every)) == 200
    assert set(every) == {k * 1000 + i for k in range(4) for i in range(50)}


def test_list_survives_reopening(tmp_path):
    d = open_store(tmp_path)
    content.add(d, Place(7), 5)
    content.add(d, Place(7), 6)
    content.remove(d, 7, 5)
    d.close()
    d = open_store(tmp_path)
    try:
        assert content.pop(d, Place(7)) == [6]
    finally:
        d.close()


def test_issued_is_named_by_its_moment_in_every_chat(db):
    content.add(db, Place(7), 5, issued=100)
    content.add(db, Place(8), 6, issued=200)
    content.add(db, Place(7), 7)
    assert content.issued(db, 99) == [] and content.issued(db, 100) == [(7, 5)]
    assert content.issued(db, 200) == [(7, 5), (8, 6)]


def test_keys_are_taken_up_to_the_named_message_with_it(db):
    for mid in (5, 6, 7):
        content.add(db, Place(7), mid, issued=100)
    assert content.take_keys(db, Place(7), 6) == [5, 6] and content.pop(db, Place(7)) == [7]
