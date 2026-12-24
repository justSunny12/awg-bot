"""Часть интерфейса в резервной копии (`bot/store/part.py`): снимок следов интерфейса и их приём.

Цена ошибки: часть чужого бота, легшая в базу, — `/start` удаляет свои сообщения по чужим номерам; приём, тронувший
базу при негодной части, — живое меню и окна потеряны ни за что; повтор той же части, применённый второй раз, —
откат показа, сделанного после первого приёма; таблица, попавшая в часть без решения, — в копию уезжают журнал
отправленного (повтор уже доставленного на новом хосте), обещание перезапуска (правка чужого сообщения), снимки,
живые записи и окна итогов (ход набора и итоги, которые ведёт текущий хост, правились бы по номерам прежнего).
"""
from __future__ import annotations

import json

from awgbot.bot.place import Place
from awgbot.bot.store import content, live, meta, nav, part, report, schema, sent
from awgbot.bot.store.db import open_db
from awgbot.bot.store.sent import Row
from tests5.bot._live import AT, db  # noqa: F401 — фикстура
from tests5.bot._live import windows

BOT = 4242
T1 = "2026-11-05T14:00:00+03:00"
T2 = "2026-11-05T14:10:00+03:00"


def _fill(d) -> None:
    for chat, menus in ((77, (10, 11, 12)), (78, (20,))):
        for m in menus:
            nav.touch(d, Place(chat), m)
    content.add(d, Place(77), 13)
    content.add(d, Place(77), 14)
    live.bind(d, "fleet:5", 77, 30, AT)
    live.bind(d, "join:2:9", 78, 31, AT)
    report.turn(d, 77, 40, T1)
    report.turn(d, 77, 41, T2)


def _table(d, sql: str) -> list[tuple]:
    with d.read() as cur:
        return [tuple(r) for r in cur.execute(sql)]


def test_the_part_brings_menus_history_and_service_messages_only(db, tmp_path):
    _fill(db)
    data = part.export(db, BOT)
    other = open_db(tmp_path / "other")
    try:
        assert part.load(other, data, BOT).why == ""
        assert (nav.live(other, Place(77)), nav.live(other, Place(78))) == (12, 20)
        assert nav.pop_history(other, Place(77)) == [10, 11, 12]
        assert content.pop(other, Place(77)) == [13, 14]
        # живые записи, окна итогов и отметка момента чата остаются за хостом, где их вели
        assert (live.of(other, "fleet:5", 77), live.of(other, "join:2:9", 78)) == (None, None)
        assert windows(other) == []
        assert _table(other, "SELECT key FROM ui_meta WHERE key LIKE 'report:%'") == []
    finally:
        other.close()


def test_the_part_brings_the_moment_of_what_was_issued(db, tmp_path):
    """Без него восстановленный бот не узнал бы ключ среди служебных, и ночь его не убрала бы."""
    content.add(db, Place(77), 13, issued=1_790_000_000)
    content.add(db, Place(77), 14)
    other = open_db(tmp_path / "other")
    try:
        assert part.load(other, part.export(db, BOT), BOT).why == ""
        assert content.issued(other, 1 << 40) == [(77, 13)]
    finally:
        other.close()


def test_the_part_round_trips_unchanged(db, tmp_path):
    _fill(db)
    data = part.export(db, BOT)
    other = open_db(tmp_path / "other")
    try:
        part.load(other, data, BOT)
        assert part.export(other, BOT) == data
    finally:
        other.close()


def test_the_own_part_replaces_what_was_there(db, tmp_path):
    _fill(db)
    other = open_db(tmp_path / "other")
    try:
        nav.touch(other, Place(99), 500)
        content.add(other, Place(99), 501)
        live.bind(other, "q:link", 99, 502, AT)
        report.turn(other, 99, 503, T2)
        part.load(other, part.export(db, BOT), BOT)
        assert nav.live(other, Place(99)) is None and nav.pop_history(other, Place(99)) == [] and content.pop(other, Place(99)) == []
        # живые записи и окна текущего хоста приём не трогает
        assert live.of(other, "q:link", 99) == 502 and windows(other) == [(99, 503)]
        assert _table(other, "SELECT key FROM ui_meta WHERE key LIKE 'report:%'") == [(f"{meta.REPORT}:99",)]
    finally:
        other.close()


def test_a_part_of_another_bot_lays_nothing(db, tmp_path):
    _fill(db)
    other = open_db(tmp_path / "other")
    try:
        nav.touch(other, Place(77), 500)
        before = part.export(other, BOT)
        assert part.load(other, part.export(db, BOT), 1).why == ""
        assert part.export(other, BOT) == before
    finally:
        other.close()


def test_a_part_of_another_kind_or_unreadable_is_format_and_the_base_is_untouched(db):
    _fill(db)
    before = part.export(db, BOT)
    good = json.loads(before)
    bad = [b"", b"\xff\xfe", b"not json", b"[]", json.dumps({**good, "kind": "awg-bot-ui/1"}).encode(),
           json.dumps({**good, "bot": "4242"}).encode(), json.dumps({**good, "bot": True}).encode(),
           # номер своего бота есть всегда (из токена): часть без номера — не наш вид
           json.dumps({**good, "bot": None}).encode(), json.dumps({k: v for k, v in good.items() if k != "bot"}).encode(),
           json.dumps({**good, "bot": 1 << 63}).encode(),
           json.dumps({**good, "tables": {"ui_nav": [[77]]}}).encode(),
           json.dumps({**good, "tables": {"ui_nav": [[77, "12"]]}}).encode(),
           # целое шире 64 бит sqlite не примет — не наш вид, а не сбой базы
           json.dumps({**good, "tables": {"ui_nav": [[77, 1 << 63]]}}).encode(),
           json.dumps({**good, "tables": {"ui_content": [[-(1 << 63) - 1, 1]]}}).encode(),
           # вложенность сверх стека разбора
           b"[" * 200000 + b"]" * 200000, b'{"kind":' + b"[" * 200000 + b"]" * 200000 + b"}",
           # два живых меню одного чата — не наш вид, а не повод потерять базу
           json.dumps({**good, "tables": {"ui_nav": [[5, 1], [5, 2]]}}).encode()]
    for data in bad:
        assert part.load(db, data, BOT).why == "format", data
        assert part.export(db, BOT) == before, data


def test_the_same_part_is_not_applied_twice(db, tmp_path):
    _fill(db)
    data = part.export(db, BOT)
    other = open_db(tmp_path / "other")
    try:
        assert part.load(other, data, BOT).why == ""
        nav.touch(other, Place(77), 600)                               # показ после приёма
        assert part.load(other, data, BOT).why == ""
        assert nav.live(other, Place(77)) == 600
    finally:
        other.close()


def test_a_new_table_without_a_line_in_the_list_stays_out_of_the_part(tmp_path):
    extra = "CREATE TABLE IF NOT EXISTS ui_extra (chat_id INTEGER NOT NULL, secret TEXT NOT NULL)"
    d = open_db(tmp_path, (*schema.DDL, extra))
    try:
        with d.tx() as cur:
            cur.execute("INSERT INTO ui_extra (chat_id, secret) VALUES (?, ?)", (77, "DUMMY-extra"))
        data = part.export(d, BOT)
        assert set(json.loads(data)["tables"]) == set(part.TABLES)
        assert b"ui_extra" not in data and b"DUMMY-extra" not in data
    finally:
        d.close()


def test_the_sent_log_the_restart_promise_zone_display_and_snapshots_stay_out(db, tmp_path):
    _fill(db)
    sent.put(db, Row(seq=7, eid=70, kind="evt_DUMMY", at=AT, chat=77, sent_at=AT))
    meta.set_restart(db, 77, 4242)
    meta.set_zone(db, "Europe/Moscow")
    meta.set_display_print(db, "DUMMY-print")
    with db.tx() as cur:
        cur.execute("INSERT INTO ui_snap (key, chat_id, at, exp, seq, title, n, rows, back) "
                    "VALUES ('snapDUMMY', 77, ?, ?, 1, 'DUMMY-title', 0, '[]', '')", (AT, AT))
        cur.execute("INSERT INTO ui_msg (chat_id, message_id, sent, kb, keys, html, cap, upd) "
                    "VALUES (77, 900, ?, '', '[]', 'DUMMY-html', 0, ?)", (AT, AT))
    data = part.export(db, BOT)
    doc = json.loads(data)
    assert set(doc) == {"kind", "bot", "tables"} and doc["bot"] == BOT
    assert set(doc["tables"]) == {"ui_nav", "ui_nav_history", "ui_content"}
    for word in (b"ui_sent", b"evt_DUMMY", b"Europe/Moscow", b"DUMMY-print", b"snapDUMMY", b"DUMMY-html",
                 b"DUMMY-title", b"restart", b"ui_live", b"fleet:5", b"join:2:9", b"ui_report", b"report:",
                 T1.encode(), T2.encode()):
        assert word not in data, word
    # и приём их не трогает: обещание, журнал и пояс того хоста остаются его
    other = open_db(tmp_path / "other")
    try:
        sent.put(other, Row(seq=8, eid=80, kind="evt_OWN", at=AT, chat=78, sent_at=AT))
        meta.set_restart(other, 78, 5)
        meta.set_zone(other, "UTC")
        part.load(other, data, BOT)
        assert meta.pop_restart(other) == (78, 5) and meta.zone(other) == "UTC"
        assert _table(other, "SELECT seq FROM ui_sent") == [(8,)]
    finally:
        other.close()

