"""Снимки событий: ключ, свой чат, вытеснение с отметкой, срок по полуночи пояса показа, пределы строк и объёма
с хвостом вызывающего и журналом отрезанного, уборка отметок, одна транзакция; новые таблицы в базе прежнего
вида."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.bot.store import expiry, open_store, schema, snaps
from awgbot.bot.store.db import open_db

UTC3 = timezone(timedelta(hours=3))
NOW = datetime(2026, 11, 5, 14, 5, tzinfo=UTC3)
LOG = "awgbot.bot.store"


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path / "ui")
    yield d
    d.close()


class Tail:
    """Хвост вызывающего: запоминает, с чем его звали."""

    def __init__(self) -> None:
        self.calls: list[tuple[int, bool]] = []

    def __call__(self, left: int, cut_here: bool) -> str:
        self.calls.append((left, cut_here))
        return f"<tail {left} {int(cut_here)}>"


def put(db, chat=1, rows=("a", "b"), *, now=NOW, tz=UTC3, n=None, missing=0, tail=None, title="T", back="cb"):
    return snaps.keep(db, chat, title, list(rows), back, n, missing, tail or Tail(), now=now, tz=tz)


def count(db, where="1"):
    with db.read() as cur:
        return cur.execute(f"SELECT count(*) FROM ui_snap WHERE {where}").fetchone()[0]


def test_keep_gives_a_ten_char_key_and_get_reads_the_snap(db):
    key = put(db, rows=["<b>x</b>", "y"], n=7, back="back")
    assert re.fullmatch(r"[a-z0-9]{10}", key)
    got = snaps.get(db, key, 1, now=NOW)
    assert isinstance(got, snaps.Snap)
    assert (got.key, got.chat, got.title, got.n, got.rows, got.back, got.message_id) == \
        (key, 1, "T", 7, ("<b>x</b>", "y"), "back", 0)
    assert got.at == expiry.iso(NOW) and got.exp == expiry.iso(expiry.expires_at(NOW, UTC3))


def test_n_defaults_to_the_number_of_rows(db):
    got = snaps.get(db, put(db, rows=["a", "b", "c"]), 1, now=NOW)
    assert isinstance(got, snaps.Snap) and got.n == 3


def test_the_51st_snap_evicts_the_earliest_and_leaves_an_evicted_mark(db):
    keys = [put(db) for _ in range(snaps.PER_CHAT + 1)]
    assert snaps.get(db, keys[0], 1, now=NOW) == snaps.Stale(expiry.iso(NOW), "evicted")
    assert all(isinstance(snaps.get(db, k, 1, now=NOW), snaps.Snap) for k in keys[1:])
    assert count(db, "chat_id = 1 AND gone = ''") == snaps.PER_CHAT


def test_other_chats_are_neither_read_nor_evicted(db, caplog):
    theirs = put(db, chat=2)
    for _ in range(snaps.PER_CHAT + 5):
        put(db, chat=1)
    assert isinstance(snaps.get(db, theirs, 2, now=NOW), snaps.Snap)
    with caplog.at_level(logging.INFO, logger=LOG):
        assert snaps.get(db, theirs, 1, now=NOW) is None
    assert any(theirs in r.getMessage() for r in caplog.records)


def test_unknown_key_is_none_with_a_log_line(db, caplog):
    with caplog.at_level(logging.INFO, logger=LOG):
        assert snaps.get(db, "zzzzzzzzzz", 1, now=NOW) is None
    assert any("zzzzzzzzzz" in r.getMessage() for r in caplog.records)


def test_reading_past_the_term_marks_it_expired_on_the_spot(db):
    key = put(db)
    end = expiry.expires_at(NOW, UTC3)
    assert isinstance(snaps.get(db, key, 1, now=end - timedelta(seconds=1)), snaps.Snap)
    assert snaps.get(db, key, 1, now=end) == snaps.Stale(expiry.iso(NOW), "expired")
    assert snaps.get(db, key, 1, now=NOW) == snaps.Stale(expiry.iso(NOW), "expired")


def test_zone_change_after_writing_does_not_move_the_term(db):
    key = put(db, tz=UTC3)
    end = expiry.expires_at(NOW, UTC3)
    assert end != expiry.expires_at(NOW, timezone(timedelta(hours=-5)))
    assert snaps.expire_due(db, now=end - timedelta(seconds=1)) == []
    assert snaps.expire_due(db, now=end) == [(key, 1)]


def test_2001_rows_keep_1999_and_the_tail_with_the_cut_in_the_log(db, caplog):
    tail = Tail()
    rows = [f"r{i}" for i in range(2001)]
    with caplog.at_level(logging.INFO, logger=LOG):
        key = put(db, rows=rows, tail=tail)
    got = snaps.get(db, key, 1, now=NOW)
    assert isinstance(got, snaps.Snap)
    assert got.rows[:-1] == tuple(rows[:1999]) and got.rows[-1] == "<tail 2 1>" and got.n == 2001
    assert tail.calls[-1] == (2, True)
    lines = [r.getMessage() for r in caplog.records if key in r.getMessage()]
    assert any("r1999" in m and "r2000" in m for m in lines)


def test_the_cut_goes_to_the_log_in_chunks_with_the_key(db, caplog):
    rows = [f"row-{i}-" + "x" * 300 for i in range(2120)]
    with caplog.at_level(logging.INFO, logger=LOG):
        key = put(db, chat=42, rows=rows)
    chunks = [r.getMessage() for r in caplog.records if key in r.getMessage() and "row-" in r.getMessage()]
    got = snaps.get(db, key, 42, now=NOW)
    assert isinstance(got, snaps.Snap)
    cut = len(rows) - (len(got.rows) - 1)
    assert len(chunks) == -(-cut // snaps.LOG_TAIL_ROWS)
    assert all("x" * (snaps.LOG_ROW_CHARS + 1) not in m for m in chunks)
    assert f"row-{len(rows) - 1}-" in chunks[-1]
    assert any("42" in r.getMessage() and key in r.getMessage() for r in caplog.records)


def test_missing_gets_its_own_tail_and_both_get_the_mixed_one(db):
    tail = Tail()
    got = snaps.get(db, put(db, rows=["a"] * 10, missing=5, tail=tail), 1, now=NOW)
    assert isinstance(got, snaps.Snap) and len(got.rows) == 11 and tail.calls[-1] == (5, False)
    got = snaps.get(db, put(db, rows=["a"] * 2001, missing=5, tail=tail), 1, now=NOW)
    assert isinstance(got, snaps.Snap) and len(got.rows) == 2000 and tail.calls[-1] == (7, True)


def test_the_tail_row_is_the_callers_text_verbatim_and_absent_when_all_fit(db):
    got = snaps.get(db, put(db, rows=["a"], missing=1, tail=lambda left, cut: "caller's own words"), 1, now=NOW)
    assert isinstance(got, snaps.Snap) and got.rows == ("a", "caller's own words")
    tail = Tail()
    got = snaps.get(db, put(db, rows=["a", "b"], tail=tail), 1, now=NOW)
    assert isinstance(got, snaps.Snap) and got.rows == ("a", "b") and tail.calls == []


def test_too_many_bytes_cut_the_snap_by_tenths_under_the_limit(db):
    rows = ["я" * 500 for _ in range(300)]                       # ≈ 300 КБ в UTF-8
    got = snaps.get(db, put(db, rows=rows), 1, now=NOW)
    assert isinstance(got, snaps.Snap)
    assert 1 < len(got.rows) - 1 < 300 and got.rows[-1].startswith("<tail ")
    assert sum(len(r.encode()) for r in got.rows) <= snaps.MAX_BYTES


def test_one_row_over_the_byte_limit_is_not_written(db, caplog):
    with caplog.at_level(logging.ERROR, logger=LOG):
        assert put(db, rows=["x" * (snaps.MAX_BYTES + 1)]) == ""
    assert count(db) == 0 and caplog.records


def test_old_marks_go_on_writing_in_their_chat(db):
    old = put(db, now=NOW - timedelta(days=200))
    assert snaps.expire_due(db, now=NOW - timedelta(days=150)) == [(old, 1)]
    put(db, chat=2)
    assert snaps.get(db, old, 1, now=NOW) == snaps.Stale(expiry.iso(NOW - timedelta(days=200)), "expired")
    put(db, chat=1)
    assert snaps.get(db, old, 1, now=NOW) is None


def test_old_marks_go_on_the_tick_and_fresh_ones_stay(db):
    old = put(db, chat=1, now=NOW - timedelta(days=200))
    fresh = put(db, chat=2, now=NOW - timedelta(days=40))
    assert sorted(snaps.expire_due(db, now=NOW)) == sorted([(old, 1), (fresh, 2)])
    assert snaps.expire_due(db, now=NOW) == []                   # следующий такт: старая отметка прочь
    assert snaps.get(db, old, 1, now=NOW) is None
    assert isinstance(snaps.get(db, fresh, 2, now=NOW), snaps.Stale)
    snaps.expire_due(db, now=NOW + timedelta(days=60))
    assert snaps.get(db, fresh, 2, now=NOW) is None


def test_expire_due_covers_every_chat_and_marks_once(db):
    a, b = put(db, chat=1), put(db, chat=2)
    end = expiry.expires_at(NOW, UTC3)
    assert sorted(snaps.expire_due(db, now=end)) == sorted([(a, 1), (b, 2)])
    assert snaps.expire_due(db, now=end) == []
    assert snaps.get(db, b, 2, now=NOW) == snaps.Stale(expiry.iso(NOW), "expired")


def test_expired_snaps_of_the_chat_become_marks_on_writing(db):
    old = put(db, now=NOW - timedelta(days=40))
    put(db, now=NOW)
    assert count(db, "gone = 'expired'") == 1
    assert snaps.get(db, old, 1, now=NOW - timedelta(days=39)) == \
        snaps.Stale(expiry.iso(NOW - timedelta(days=40)), "expired")


def test_marks_of_a_chat_are_capped_oldest_first(db):
    keys = [put(db) for _ in range(snaps.PER_CHAT + snaps.TOMBS_PER_CHAT + 20)]
    assert count(db, "chat_id = 1 AND gone = ''") == snaps.PER_CHAT
    assert count(db, "chat_id = 1 AND gone != ''") == snaps.TOMBS_PER_CHAT
    assert snaps.get(db, keys[0], 1, now=NOW) is None
    assert snaps.get(db, keys[20], 1, now=NOW) == snaps.Stale(expiry.iso(NOW), "evicted")


def test_a_key_taken_by_a_mark_or_another_chat_is_not_reused(db, monkeypatch):
    seq = iter(["aaaaaaaaaa", "aaaaaaaaaa", "bbbbbbbbbb", "aaaaaaaaaa", "bbbbbbbbbb", "cccccccccc"])
    monkeypatch.setattr(snaps, "new_key", lambda: next(seq))
    first = put(db, now=NOW - timedelta(days=40))
    snaps.expire_due(db, now=NOW)
    assert first == "aaaaaaaaaa" and isinstance(snaps.get(db, first, 1, now=NOW), snaps.Stale)
    assert put(db, chat=1) == "bbbbbbbbbb"
    assert put(db, chat=2) == "cccccccccc"


def test_a_failed_write_rolls_back_the_sweep_too(db):
    keys = [put(db) for _ in range(snaps.PER_CHAT)]
    with db.tx() as cur:
        cur.execute("CREATE TRIGGER no_snap BEFORE INSERT ON ui_snap BEGIN SELECT RAISE(ABORT, 'no'); END")
    assert put(db) == ""
    assert isinstance(snaps.get(db, keys[0], 1, now=NOW), snaps.Snap)


def test_the_new_tables_appear_in_a_base_of_the_previous_kind(tmp_path):
    d = open_db(tmp_path, schema.DDL[:4])
    with d.read() as cur:
        assert "ui_snap" not in {r[0] for r in cur.execute("SELECT name FROM sqlite_master")}
    d.close()
    d = open_store(tmp_path)
    try:
        with d.read() as cur:
            names = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            kind = cur.execute("SELECT value FROM ui_meta WHERE key = ?", (schema.KIND_KEY,)).fetchone()[0]
        assert {"ui_meta", "ui_nav", "ui_nav_history", "ui_content", "ui_snap", "ui_msg"} <= names
        assert kind == schema.KIND == "awg-bot-ui/2"
        key = put(d)
    finally:
        d.close()
    d = open_store(tmp_path)
    try:
        assert isinstance(snaps.get(d, key, 1, now=NOW), snaps.Snap)
    finally:
        d.close()


def test_keep_is_called_off_the_loop_through_run(db):
    import asyncio

    async def main():
        key = await db.run(snaps.keep, 1, "T", ["a"], "", None, 0, Tail(), now=NOW, tz=UTC3)
        return key, await db.run(snaps.get, key, 1, now=NOW)

    key, got = asyncio.run(main())
    assert isinstance(got, snaps.Snap) and got.key == key
