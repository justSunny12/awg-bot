"""Живое меню и история меню: одно живое на чат, прежнее называется, история без повторов и до 30."""
from __future__ import annotations

import asyncio
import sqlite3
import threading

import pytest

from awgbot.bot.place import Place
from awgbot.bot.store import nav, open_store


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path / "ui")
    yield d
    d.close()


def test_touch_names_the_previous_live_menu_and_replaces_it(db):
    assert nav.live(db, Place(7)) is None
    assert nav.touch(db, Place(7), 10) is None
    assert nav.touch(db, Place(7), 11) == 10
    assert nav.live(db, Place(7)) == 11


def test_touching_the_live_menu_again_names_itself_and_keeps_it(db):
    nav.touch(db, Place(7), 10)
    assert nav.touch(db, Place(7), 10) == 10
    assert nav.live(db, Place(7)) == 10 and nav.pop_history(db, Place(7)) == [10]


def test_chats_do_not_share_live_menu_or_history(db):
    nav.touch(db, Place(1), 10)
    nav.touch(db, Place(2), 20)
    assert (nav.live(db, Place(1)), nav.live(db, Place(2))) == (10, 20)
    assert nav.pop_history(db, Place(1)) == [10] and nav.live(db, Place(2)) == 20 and nav.pop_history(db, Place(2)) == [20]


def test_live_menu_and_history_change_in_one_transaction(db):
    """Не записалась история — живое меню прежнее: оба шага идут одной транзакцией."""
    nav.touch(db, Place(7), 10)
    with db.tx() as cur:
        cur.execute("CREATE TRIGGER no99 BEFORE INSERT ON ui_nav_history WHEN NEW.message_id = 99 "
                    "BEGIN SELECT RAISE(ABORT, 'no'); END")
    with pytest.raises(sqlite3.IntegrityError):
        nav.touch(db, Place(7), 99)
    assert nav.live(db, Place(7)) == 10 and nav.pop_history(db, Place(7)) == [10]


def test_history_keeps_order_without_repeats(db):
    for m in (10, 11, 10, 12, 11):
        nav.touch(db, Place(7), m)
    assert nav.pop_history(db, Place(7)) == [10, 11, 12]


def test_history_keeps_the_newest_thirty(db):
    for m in range(1, 36):
        nav.touch(db, Place(7), m)
    assert nav.HISTORY_CAP == 30
    assert nav.pop_history(db, Place(7)) == list(range(6, 36))


def test_history_order_holds_after_another_chat_is_cleared(db):
    """Порядок истории не ломается, когда очищается чат с самыми новыми строками таблицы."""
    nav.touch(db, Place(1), 10)
    nav.touch(db, Place(2), 20)
    nav.touch(db, Place(2), 21)
    nav.pop_history(db, Place(2))
    nav.touch(db, Place(1), 5)
    nav.touch(db, Place(1), 3)
    assert nav.pop_history(db, Place(1)) == [10, 5, 3]


def test_pop_history_clears_it_and_keeps_the_live_menu(db):
    nav.touch(db, Place(7), 10)
    nav.touch(db, Place(7), 11)
    assert nav.pop_history(db, Place(7)) == [10, 11]
    assert nav.pop_history(db, Place(7)) == []
    assert nav.live(db, Place(7)) == 11


def test_set_live_does_not_touch_history_and_none_forgets(db):
    nav.touch(db, Place(7), 10)
    nav.set_live(db, Place(7), 42)
    assert nav.live(db, Place(7)) == 42 and nav.touch(db, Place(7), 43) == 42
    nav.set_live(db, Place(7), None)
    assert nav.live(db, Place(7)) is None
    assert nav.pop_history(db, Place(7)) == [10, 43]


def test_live_menu_and_history_survive_reopening(tmp_path):
    d = open_store(tmp_path)
    nav.touch(d, Place(7), 10)
    nav.touch(d, Place(7), 11)
    d.close()
    d = open_store(tmp_path)
    try:
        assert nav.live(d, Place(7)) == 11 and nav.touch(d, Place(7), 12) == 11
        assert nav.pop_history(d, Place(7)) == [10, 11, 12]
    finally:
        d.close()


def test_two_threads_touching_one_chat_agree(db):
    """Два показа в один чат разом: каждый называет своё прежнее, живым остаётся последнее."""
    for round_ in range(40):
        base = round_ * 10
        nav.touch(db, Place(7), base)
        gate = threading.Barrier(2)
        got: dict[int, int | None] = {}

        def show(m: int) -> None:
            gate.wait()
            got[m] = nav.touch(db, Place(7), m)

        threads = [threading.Thread(target=show, args=(base + k,)) for k in (1, 2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        first, second = sorted(got, key=lambda m: got[m] != base)
        assert got[first] == base and got[second] == first
        assert nav.live(db, Place(7)) == second
    assert len(nav.pop_history(db, Place(7))) == nav.HISTORY_CAP


def test_run_calls_the_store_off_the_event_loop_thread(db):
    loop_thread = threading.get_ident()

    def where(d, chat):
        return threading.get_ident(), nav.touch(d, Place(chat), 5)

    async def main():
        return await db.run(where, 7), await db.run(nav.live, Place(7))

    (ident, prev), live = asyncio.run(main())
    assert ident != loop_thread and prev is None and live == 5
