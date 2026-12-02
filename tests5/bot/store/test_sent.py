"""Журнал «отправлено, исход не назван» (`bot/store/sent.py`).

Цена ошибки: запись без совпадения по всем четырём полям — после восстановления базы агента новое событие с
тем же номером строки принято за отправленное и молча подтверждено, не дойдя; запись, не пережившая
переоткрытия базы, — второе сообщение после падения бота между отправкой и подтверждением.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.bot.store import FILE, open_store, schema, sent
from awgbot.bot.store.sent import Row

T0 = datetime(2026, 11, 5, 11, 0, tzinfo=timezone.utc)


def _row(seq: int = 1, eid: int = 10, kind: str = "evt_backup_done", at: str = "2026-11-05T14:00:00+03:00",
         sent_at: datetime = T0, chat: int = 77) -> Row:
    return Row(seq, eid, kind, at, chat, sent_at.isoformat(timespec="seconds"))


def _known(db: object, seq: int, eid: int, kind: str, at: str) -> frozenset[int]:
    key = (seq, eid, kind, at)
    return sent.chats(db, [key]).get(key, frozenset())  # type: ignore[arg-type]


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path)
    yield d
    d.close()


def test_a_put_row_is_known_and_dropped_after_its_outcome(db):
    r = _row()
    assert not _known(db, r.seq, r.eid, r.kind, r.at)
    sent.put(db, r)
    assert _known(db, r.seq, r.eid, r.kind, r.at) == {77}
    sent.drop(db, [r.seq])
    assert not _known(db, r.seq, r.eid, r.kind, r.at)


@pytest.mark.parametrize("other", [dict(eid=11), dict(kind="evt_backup_partial"),
                                   dict(at="2026-11-05T14:00:01+03:00")])
def test_the_same_seq_of_another_event_is_not_sent(db, other):
    r = _row()
    sent.put(db, r)
    probe = {"seq": r.seq, "eid": r.eid, "kind": r.kind, "at": r.at, **other}
    assert not _known(db, **probe)


def test_a_reused_seq_replaces_the_old_row(db):
    sent.put(db, _row(eid=10))
    sent.put(db, _row(eid=12))
    assert _known(db, 1, 12, "evt_backup_done", "2026-11-05T14:00:00+03:00")
    assert not _known(db, 1, 10, "evt_backup_done", "2026-11-05T14:00:00+03:00")


def test_dropping_nothing_or_unknown_rows_is_harmless(db):
    sent.put(db, _row())
    sent.drop(db, [])
    sent.drop(db, [99])
    assert _known(db, 1, 10, "evt_backup_done", "2026-11-05T14:00:00+03:00")


def test_the_journal_survives_reopening(tmp_path):
    d = open_store(tmp_path)
    sent.put(d, _row(seq=3, eid=30))
    d.close()
    d = open_store(tmp_path)
    try:
        assert _known(d, 3, 30, "evt_backup_done", "2026-11-05T14:00:00+03:00")
    finally:
        d.close()


def test_stale_rows_are_those_sent_before_and_no_longer_waiting(db):
    gone = _row(seq=1, eid=10, sent_at=T0 - timedelta(minutes=5))
    waiting = _row(seq=2, eid=20, sent_at=T0 - timedelta(minutes=5))
    fresh = _row(seq=3, eid=30, sent_at=T0 + timedelta(seconds=1))
    for r in (gone, waiting, fresh):
        sent.put(db, r)
    keep = [(waiting.seq, waiting.eid, waiting.kind, waiting.at)]
    assert sent.stale(db, T0, keep) == [gone]


def test_a_reused_seq_in_the_queue_does_not_keep_the_old_row(db):
    old = _row(seq=1, eid=10, sent_at=T0 - timedelta(minutes=1))
    sent.put(db, old)
    assert sent.stale(db, T0, [(1, 11, old.kind, old.at)]) == [old]


def test_an_unreadable_send_moment_counts_as_old(db):
    r = Row(4, 40, "evt_x", "2026-11-05T14:00:00+03:00", 77, "DUMMY")
    sent.put(db, r)
    assert sent.stale(db, T0) == [r]


def test_send_moments_with_other_offsets_compare_by_absolute_time(db):
    r = _row(sent_at=(T0 - timedelta(seconds=1)).astimezone(timezone(timedelta(hours=5))))
    sent.put(db, r)
    assert sent.stale(db, T0) == [r]


def test_the_journal_table_holds_no_texts(tmp_path):
    open_store(tmp_path).close()
    con = sqlite3.connect(tmp_path / FILE)
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(ui_sent)")]
    finally:
        con.close()
    assert cols == ["seq", "eid", "kind", "at", "chat", "sent_at"]
    assert any("ui_sent" in s for s in schema.DDL)
