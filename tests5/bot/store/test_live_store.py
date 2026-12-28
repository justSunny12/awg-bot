"""Записи живых сообщений, окна итогов обновления и обещание перезапуска в базе бота.

Цена ошибки: запись, не пережившая перезапуск бота, — новый процесс шлёт второе сообщение того же хода; записи без
потолка копятся от ходов, не дошедших до конца; обещание не одноразовое — каждый возврат агента переписывает
давно исполненное сообщение; окна без отметки момента — запоздалый итог оставляет вторую живую «В меню».
"""
from __future__ import annotations

import sqlite3

from awgbot.bot.store import FILE, live, meta, open_store, report, schema
from tests5.bot._live import AT, db  # noqa: F401 — фикстура
from tests5.bot._live import windows

T1 = "2026-11-05T14:00:00+03:00"
T2 = "2026-11-05T14:10:00+03:00"


def test_a_bound_key_names_its_message_per_chat_until_unbound(db):
    live.bind(db, "fleet:5", 77, 500, AT)
    live.bind(db, "fleet:5", 78, 600, AT)
    assert live.of(db, "fleet:5", 77) == 500 and live.of(db, "fleet:5", 78) == 600
    assert live.of(db, "fleet:6", 77) is None
    live.unbind(db, "fleet:5", 77)
    assert live.of(db, "fleet:5", 77) is None and live.of(db, "fleet:5", 78) == 600


def test_the_leading_key_is_the_last_of_its_kind_in_its_chat(db):
    for key, chat in (("join:2:a", 77), ("join:3:b", 77), ("fleet:5", 77), ("join:4:c", 78)):
        live.bind(db, key, chat, 500, AT)
    live.lead(db, "join:2:a", 77)
    live.lead(db, "join:9:z", 77)
    assert live.held(db, "join") == [("join:3:b", 77, 500), ("join:4:c", 78, 500), ("join:2:a", 77, 500)]
    live.lead(db, "join:3:b", 77)
    assert [k for k, chat, _ in live.held(db, "join") if chat == 77] == ["join:2:a", "join:3:b"]


def test_records_survive_reopening(tmp_path):
    d = open_store(tmp_path)
    live.bind(d, "join:2:9", 77, 501, AT)
    meta.set_restart(d, 77, 42)
    d.close()
    d = open_store(tmp_path)
    try:
        assert live.of(d, "join:2:9", 77) == 501
        assert meta.pop_restart(d) == (77, 42)
    finally:
        d.close()


def test_records_are_capped_oldest_first_and_a_rebind_is_fresh(db):
    live.bind(db, "fleet:0", 77, 1, AT)
    for n in range(1, live.CAP + 1):
        live.bind(db, f"fleet:{n}", 77, n + 1, AT)
        if n == 1:
            live.bind(db, "fleet:0", 77, 1, AT)                 # перепривязка — свежая
    assert sum(live.of(db, f"fleet:{n}", 77) is not None for n in range(live.CAP + 1)) == live.CAP
    assert live.of(db, "fleet:0", 77) == 1
    assert live.of(db, "fleet:1", 77) is None


def test_records_of_a_kind_are_listed_and_only_unchanged_ones_are_dropped(db):
    for key, chat, message in (("fleet:5", 77, 500), ("fleet:5", 78, 600), ("fleetx:1", 77, 1), ("join:2:9", 77, 2)):
        live.bind(db, key, chat, message, AT)
    rows = live.held(db, "fleet")
    assert rows == [("fleet:5", 77, 500), ("fleet:5", 78, 600)]
    live.bind(db, "fleet:5", 78, 601, AT)
    live.drop(db, rows)
    assert live.of(db, "fleet:5", 77) is None and live.of(db, "fleet:5", 78) == 601, "перепривязанная запись снята"
    assert sum(len(live.held(db, kind)) for kind in ("fleet", "fleetx", "join")) == 3


def test_the_restart_promise_is_one_shot_and_the_last_wins(db):
    assert meta.pop_restart(db) is None
    meta.set_restart(db, 77, 41)
    meta.set_restart(db, 78, 42)
    assert meta.pop_restart(db) == (78, 42)
    assert meta.pop_restart(db) is None


def test_a_new_window_dismisses_all_previous_and_is_the_only_one_kept(db):
    assert report.turn(db, 77, 1, T1) == []
    assert report.turn(db, 77, 2, T2) == [1]
    assert windows(db) == [(77, 2)]
    assert report.turn(db, 77, 2, T2) == [], "окно не снимает кнопку с самого себя"


def test_windows_and_the_mark_are_per_chat(db):
    report.turn(db, 77, 1, T2)
    assert report.turn(db, 78, 2, T1) == [], "окно чата 78 не запоздалое по отметке чата 77"
    assert windows(db) == [(77, 1), (78, 2)]
    assert meta._get(db, "report:77") == T2 and meta._get(db, "report:78") == T1


def test_a_window_older_than_the_mark_loses_only_its_own_button(db):
    report.turn(db, 77, 2, T2)
    assert report.turn(db, 77, 1, T1) == [1]
    assert windows(db) == [(77, 2)]


def test_an_announcement_without_its_own_button_dismisses_and_raises_the_mark(db):
    report.turn(db, 77, 1, T1)
    assert report.turn(db, 77, None, T2) == [1]
    assert windows(db) == []
    assert report.turn(db, 77, 3, T1) == [3]


def test_a_pressed_window_clears_the_chat_and_raises_the_mark(db):
    report.turn(db, 77, 1, T1)
    report.turn(db, 77, 2, T2)
    assert report.turn(db, 77, 1, T1, remember=False) == [2], "нажатое окно не запоздалое"
    assert windows(db) == []
    assert meta._get(db, "report:77") == T2, "отметка не опускается"


def test_offsets_compare_by_absolute_time(db):
    report.turn(db, 77, 1, "2026-11-05T14:00:00+03:00")
    assert report.turn(db, 77, 2, "2026-11-05T11:30:00+00:00") == [1]


def test_an_unreadable_moment_is_not_late_and_keeps_the_mark(db):
    report.turn(db, 77, 1, T2)
    assert report.turn(db, 77, 2, "DUMMY") == [1]
    assert report.turn(db, 77, 3, T1) == [3]


def test_at_most_cap_windows_are_kept(db):
    for n in range(report.CAP + 5):
        report.turn(db, 77, n, f"2026-11-05T14:{n:02d}:00+03:00")
    assert len(windows(db)) <= report.CAP


def test_the_tables_exist_in_the_schema(tmp_path):
    open_store(tmp_path).close()
    con = sqlite3.connect(tmp_path / FILE)
    try:
        live_cols = [r[1] for r in con.execute("PRAGMA table_info(ui_live)")]
        report_cols = [r[1] for r in con.execute("PRAGMA table_info(ui_report)")]
    finally:
        con.close()
    assert live_cols == ["key", "chat", "message", "at"] and report_cols == ["chat", "message", "at"]
    assert any("ui_live" in s for s in schema.DDL) and any("ui_report" in s for s in schema.DDL)
