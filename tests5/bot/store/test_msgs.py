"""Записи сообщений: запись только при причине, привязка только своего живого непоказанного снимка, отпуск
ушедшей ссылки, снятие с снимками и без, к правке — мёртвые ключи и «Скрыть» по сроку, уборка 90 дней; запись
и привязка — одной транзакцией."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.bot.callbacks import HideCB, HideKeepCB
from awgbot.bot.store import expiry, msgs, open_store, snaps
from awgbot.render.textfmt import rich

UTC3 = timezone(timedelta(hours=3))
NOW = datetime(2026, 11, 5, 14, 5, tzinfo=UTC3)
SENT = expiry.iso(NOW)


def kb(*data: str) -> str:
    return json.dumps({"inline_keyboard": [[{"text": "x", "callback_data": d}] for d in data]})


HIDE = kb("hd")
ACT = kb("pg|a|1")
DOOR = rich.para(rich.go("cl-3", "Ксюша"))
OTHER_DOOR = rich.para(rich.go("cl-4", "Артём"))


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path / "ui")
    yield d
    d.close()


def snap(db, chat=1, now=NOW):
    return snaps.keep(db, chat, "T", ["a"], "", None, 0, lambda left, cut: "", now=now, tz=UTC3)


def put(db, chat=1, mid=10, *, keys=(), html="<a>", kb=None, cap=None, sent=SENT, now=NOW):
    return msgs.put(db, chat, mid, sent, html, kb, list(keys), cap, now=now)


def shown_by(db, key, chat=1):
    got = snaps.get(db, key, chat, now=NOW)
    return got.message_id if isinstance(got, snaps.Snap) else None


def test_the_hide_data_is_the_hide_button_of_the_bot():
    assert (msgs.HIDE_CB, msgs.KEEP_CB) == (HideCB().pack(), HideKeepCB().pack())


def test_buttons_are_told_apart_and_unreadable_keyboard_has_none():
    assert msgs.kb_has_hide(kb("x", "hd")) and msgs.kb_has_action(kb("x", "hd"))
    assert msgs.kb_has_hide(HIDE) and not msgs.kb_has_action(HIDE)
    assert not msgs.kb_has_hide("{nope") and not msgs.kb_has_action("") and not msgs.kb_has_hide(None)


def test_a_record_is_kept_only_for_a_reason(db):
    assert put(db, mid=1, kb=ACT) is False and msgs.get(db, 1, 1) is None
    put(db, mid=2, kb=HIDE)
    put(db, mid=3, html=DOOR)
    key = snap(db)
    assert put(db, mid=4, keys=[key]) is True
    assert [m.mid for m in msgs.all(db, 1)] == [2, 3, 4]
    rec = msgs.get(db, 1, 4)
    assert rec is not None and rec.keys == (key,) and rec.html == "<a>" and rec.sent == SENT


def test_html_is_kept_only_with_bound_keys_or_buttons_in_it(db):
    put(db, mid=2, kb=HIDE, html="<b>t</b>")
    rec = msgs.get(db, 1, 2)
    assert rec is not None and rec.html == ""
    put(db, mid=2, kb=HIDE, html=DOOR)
    rec = msgs.get(db, 1, 2)
    assert rec is not None and rec.html == DOOR
    put(db, mid=3, html=DOOR)
    put(db, mid=3, html="<p>t</p>")                            # кнопок в тексте не стало — причины нет
    assert msgs.get(db, 1, 3) is None


def test_an_edit_rewrites_the_record_in_its_own_place(db):
    """Замена строки давала бы ей новый номер и правку индекса ключа на каждое нажатие."""
    def places():
        with db.read() as cur:
            return dict(cur.execute("SELECT message_id, rowid FROM ui_msg").fetchall())
    put(db, mid=10, html=DOOR, kb=HIDE)
    put(db, mid=11, html=DOOR)
    was = places()
    later = NOW + timedelta(minutes=5)
    put(db, mid=10, html=OTHER_DOOR, kb=ACT, cap=True, sent=expiry.iso(later), now=later)
    assert places() == was
    assert msgs.get(db, 1, 10) == msgs.Msg(1, 10, SENT, ACT, (), OTHER_DOOR, True, expiry.iso(later))
    assert msgs.get(db, 1, 11).html == DOOR


def test_only_an_own_live_unshown_snap_binds(db):
    theirs = snap(db, chat=2)
    gone = snap(db)
    for _ in range(snaps.PER_CHAT):
        snap(db)
    assert isinstance(snaps.get(db, gone, 1, now=NOW), snaps.Stale)
    shown = snap(db)
    put(db, mid=11, keys=[shown])
    assert put(db, mid=10, keys=[theirs, shown, gone]) is False
    assert msgs.get(db, 1, 10) is None
    assert shown_by(db, theirs, 2) == 0 and shown_by(db, shown) == 11
    past = snap(db, chat=3, now=NOW - timedelta(days=40))       # срок вышел, отметки ещё нет
    assert put(db, chat=3, keys=[past]) is False and msgs.get(db, 3, 10) is None


def test_binding_the_same_message_again_is_true_without_a_new_snap_write(db):
    key = snap(db)
    assert put(db, keys=[key]) is True
    assert put(db, keys=[key]) is False                        # уже в записи
    msgs.final(db, 1, 10)                                      # запись потерялась, привязка осталась
    assert put(db, keys=[key]) is True and shown_by(db, key) == 10
    rec = msgs.get(db, 1, 10)
    assert rec is not None and rec.keys == (key,)


def test_a_link_gone_from_the_text_releases_the_snap_without_deleting(db):
    key = snap(db)
    put(db, keys=[key], kb=HIDE)
    put(db, keys=[], kb=None)
    rec = msgs.get(db, 1, 10)
    assert rec is not None and rec.keys == () and rec.kb == HIDE
    assert shown_by(db, key) == 0
    assert put(db, mid=11, keys=[key]) is True


def test_none_fields_keep_their_values_and_sent_keeps_the_first(db):
    put(db, kb=HIDE, cap=True)
    put(db, sent=expiry.iso(NOW + timedelta(hours=1)), now=NOW + timedelta(hours=1))
    rec = msgs.get(db, 1, 10)
    assert rec is not None and (rec.kb, rec.cap, rec.sent) == (HIDE, True, SENT)
    assert rec.upd == expiry.iso(NOW + timedelta(hours=1))
    put(db, kb="")
    assert msgs.get(db, 1, 10) is None


def test_forget_with_snaps_drops_them_without_a_mark(db):
    key = snap(db)
    put(db, keys=[key])
    assert msgs.forget(db, 1, 10, True) == [key]
    assert msgs.get(db, 1, 10) is None and snaps.get(db, key, 1, now=NOW) is None


def test_forget_without_snaps_releases_them(db):
    key = snap(db)
    put(db, keys=[key])
    assert msgs.forget(db, 1, 10, False) == []
    assert msgs.get(db, 1, 10) is None and shown_by(db, key) == 0
    assert msgs.forget(db, 1, 10, True) == []


def test_final_keeps_the_marks(db):
    key = snap(db)
    put(db, keys=[key])
    for _ in range(snaps.PER_CHAT):
        snap(db)
    msgs.final(db, 1, 10)
    assert msgs.get(db, 1, 10) is None
    assert snaps.get(db, key, 1, now=NOW) == snaps.Stale(expiry.iso(NOW), "evicted")


def test_due_names_dead_keys(db):
    live, doomed = snap(db), snap(db)
    put(db, keys=[live, doomed])
    assert msgs.due(db, now=NOW, tz=UTC3) == []
    for _ in range(snaps.PER_CHAT - 1):
        snap(db)
    got = msgs.due(db, now=NOW, tz=UTC3)
    assert [(d.mid, d.dead, d.hide) for d in got] == [(10, (live,), False)]
    end = expiry.expires_at(NOW, UTC3)
    got = msgs.due(db, now=end, tz=UTC3)
    assert got[0].dead == (live, doomed)


def test_due_names_an_old_or_hopeless_hide(db):
    put(db, mid=1, kb=HIDE)
    put(db, mid=2, kb=HIDE, sent=expiry.iso(NOW - timedelta(seconds=expiry.HIDE_KEEP_S)))
    put(db, mid=3, kb=HIDE, sent="garbage")
    put(db, mid=4, kb=ACT, html=DOOR, sent="garbage")
    got = msgs.due(db, now=NOW, tz=UTC3)
    assert [(d.mid, d.hide, d.dead) for d in got] == [(2, True, ()), (3, True, ())]


def test_due_one_and_the_chat_filter(db):
    put(db, chat=-1, mid=1, kb=HIDE, sent="garbage")
    put(db, chat=-100, mid=1, kb=HIDE, sent="garbage")
    assert [d.chat for d in msgs.due(db, now=NOW, tz=UTC3, chat=-1)] == [-1]
    assert [m.chat for m in msgs.all(db, -1)] == [-1]
    assert len(msgs.all(db)) == 2
    one = msgs.due_one(db, -100, 1, now=NOW, tz=UTC3)
    assert one is not None and one.hide
    assert msgs.due_one(db, -100, 2, now=NOW, tz=UTC3) is None


def test_set_kb_keeps_keys_and_text_and_drops_a_reasonless_record(db):
    key = snap(db)
    put(db, mid=1, keys=[key], html="<t>", kb=HIDE)
    msgs.set_kb(db, 1, 1, SENT, ACT, now=NOW)
    rec = msgs.get(db, 1, 1)
    assert rec is not None and (rec.keys, rec.html, rec.kb) == ((key,), "<t>", ACT)
    put(db, mid=2, kb=HIDE)
    msgs.set_kb(db, 1, 2, SENT, ACT, now=NOW)
    assert msgs.get(db, 1, 2) is None


def test_sweep_drops_records_unchanged_for_90_days(db):
    put(db, mid=1, kb=HIDE, now=NOW - timedelta(days=91))
    put(db, mid=2, kb=HIDE, now=NOW - timedelta(days=89))
    assert msgs.sweep(db, now=NOW) == 1
    assert [m.mid for m in msgs.all(db)] == [2]
    assert msgs.sweep(db, now=NOW) == 0


def test_a_failed_record_write_rolls_back_the_binding(db):
    key = snap(db)
    with db.tx() as cur:
        cur.execute("CREATE TRIGGER no_msg BEFORE INSERT ON ui_msg BEGIN SELECT RAISE(ABORT, 'no'); END")
    with pytest.raises(sqlite3.IntegrityError):
        put(db, keys=[key])
    assert shown_by(db, key) == 0


def test_records_survive_reopening(tmp_path):
    d = open_store(tmp_path)
    put(d, kb=HIDE, cap=True)
    d.close()
    d = open_store(tmp_path)
    try:
        rec = msgs.get(d, 1, 10)
        assert rec is not None and (rec.kb, rec.cap) == (HIDE, True)
    finally:
        d.close()


# ── запись по итогу своей правки: сверка и запись одной транзакцией ──

def test_settle_writes_when_the_record_is_the_same(db):
    key = snap(db)
    put(db, keys=[key], kb=HIDE, html="<a>")
    expect = msgs.get(db, 1, 10)
    later = NOW + timedelta(minutes=1)
    assert msgs.settle(db, 1, 10, expect, SENT, "<b>", "", [key], None, now=later) is True
    rec = msgs.get(db, 1, 10)
    assert rec is not None and (rec.html, rec.kb, rec.keys, rec.upd) == ("<b>", "", (key,), expiry.iso(later))


def test_settle_writes_nothing_when_a_field_changed(db):
    put(db, kb=HIDE, html=DOOR)
    expect = msgs.get(db, 1, 10)
    put(db, html=OTHER_DOOR)
    assert msgs.settle(db, 1, 10, expect, SENT, "", "", [], None, now=NOW) is False
    rec = msgs.get(db, 1, 10)
    assert rec is not None and (rec.kb, rec.html) == (HIDE, OTHER_DOOR)


def test_settle_writes_nothing_when_the_record_is_gone(db):
    key = snap(db)
    put(db, keys=[key])
    expect = msgs.get(db, 1, 10)
    msgs.forget(db, 1, 10, False)
    assert msgs.settle(db, 1, 10, expect, SENT, "<a>", HIDE, [key], now=NOW) is False
    assert msgs.get(db, 1, 10) is None and shown_by(db, key) == 0


def test_settle_does_not_touch_a_record_of_another_chat_with_the_same_number(db):
    put(db, chat=1, kb=HIDE)
    put(db, chat=2, kb=HIDE, html=DOOR)
    expect = msgs.get(db, 1, 10)
    assert msgs.settle(db, 1, 10, expect, SENT, OTHER_DOOR, ACT, [], now=NOW) is True
    mine = msgs.get(db, 1, 10)
    assert mine is not None and (mine.kb, mine.html) == (ACT, OTHER_DOOR)
    other = msgs.get(db, 2, 10)
    assert other is not None and (other.kb, other.html) == (HIDE, DOOR)
