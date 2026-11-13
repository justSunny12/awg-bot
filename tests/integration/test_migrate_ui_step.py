"""Шаг 2 схемы: следы интерфейса бота базы 4.2 — в файл переноса его хранилища.

Строки `ui_state` и ключи `nav_history:*`, `list_snap:*` (шаг 1 разложил их по таблице
владельца) выписываются рядом с базой видом, который хранилище бота забирает при
первом открытии, и только потом уходят из базы. Проверяется на наборе `gateway_host`
(единственный набор 4.2 со следами) и на базе со всеми видами следов.

Цена ошибки: следы, удалённые раньше, чем легли в файл, — после обновления каждому
пользователю новое меню рядом с прежним живым; файл, дописанный повтором шага, — меню и
история в хранилище вдвое; прежние шаги, задетые новым, — база установки 4.2 не
переводится.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

import pytest

from awgbot.agent.kernel import migrate, state
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.errors import StepFailedError
from awgbot.agent.kernel.steps import s001, s002
from awgbot.bot import store
from awgbot.common import uiport
from awgbot.infra.db import Database
from tests.integration.test_migrate_420 import _menus, _migrated, _restore

pytestmark = pytest.mark.integration

ROWS = [(5550001, 120, "[118, 119]"), (5550002, None, None), (-1001234567890, 77, None)]
KEYS = {"nav_history:5550001": "[100, 110, 120]",
        "list_snap:aaaaaaaaa1": json.dumps({"v": 2, "chat": 5550001, "rows": ["r1"], "title": "t", "n": 1}),
        "list_snap:m:5550001:120": json.dumps({"v": 1, "chat": 5550001, "mid": 120, "keys": ["aaaaaaaaa1"]})}


def _at_step_one(path: Path) -> None:
    """База 4.2 из набора `clean`, переведённая только шагом 1, и следы всех видов в ней."""
    _restore("clean", path)
    kernel = Kernel(str(path))
    try:
        migrate.run(kernel, steps=migrate.STEPS[:1], schema=tuple(Database.schema_statements()))
        with kernel.tx(immediate=True):
            con = kernel.conn()
            con.executemany("INSERT INTO ui_state (chat_id, nav_message_id, content_msg_ids) VALUES (?, ?, ?)", ROWS)
            for key, value in {**KEYS, "broadcast_extended": "1"}.items():
                state.put(con, key, value)
    finally:
        kernel.close()


def _base_rows(path: Path) -> tuple[int, list[str]]:
    con = sqlite3.connect(str(path))
    try:
        keys = [k for k, _v in state.select(con, prefix="nav_history:")] + \
               [k for k, _v in state.select(con, prefix="list_snap:")]
        return con.execute("SELECT COUNT(*) FROM ui_state").fetchone()[0], sorted(keys)
    finally:
        con.close()


def _moved(path: Path) -> Path:
    return Path(uiport.paths_for_base(path)[1])


def test_the_steps_before_it_stay_as_they_were_and_it_is_the_second():
    assert [(s.number, s.title, s.run, s.fk_off, s.rev) for s in migrate.STEPS[:1]] == [
        (1, s001.TITLE, s001.run, True, 2)], "прежний шаг задет"
    assert migrate.STEPS[1].run is s002.run and (migrate.STEPS[1].number, migrate.STEPS[1].rev) == (2, 1)


def test_the_traces_of_a_4_2_base_land_in_the_transfer_file_and_leave_the_base(tmp_path):
    path = tmp_path / "bot.db"
    _at_step_one(path)
    db = Database(str(path))
    try:
        report = db.migrate_schema()
    finally:
        db.close()
    assert [s.number for s in report.steps][:1] == [2]
    data = json.loads(_moved(path).read_text(encoding="utf-8"))
    assert data == {"format": "awg-bot-ui/1",
                    "ui_state": [{"chat_id": c, "nav_message_id": n, "content_msg_ids": ids} for c, n, ids in sorted(ROWS)],
                    "state": dict(sorted(KEYS.items()))}
    assert _base_rows(path) == (0, [])
    con = sqlite3.connect(str(path))
    try:
        assert state.get(con, "broadcast_extended") == "1", "ключ того же владельца, но не след интерфейса, ушёл"
    finally:
        con.close()
    counts = report.steps[0].counts
    assert dict(counts[s002.TABLE].accounted) == {s002.MOVED: len(ROWS)} and counts[s002.TABLE].before == len(ROWS)
    assert dict(counts[s002.STATE].accounted) == {s002.MOVED: len(KEYS)}


def test_the_store_takes_the_file_with_every_record(tmp_path):
    path = tmp_path / "bot.db"
    _at_step_one(path)
    _migrated(path)[0].close()
    st = store.for_base(str(path))
    assert st.get_nav_message_id(5550001) == 120 and st.get_nav_message_id(-1001234567890) == 77
    with st.files.read() as c:
        got = {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
               for t in ("nav", "content", "nav_history", "list_snap", "list_msg")}
    assert got == {"nav": 3, "content": 2, "nav_history": 3, "list_snap": 1, "list_msg": 1}
    assert not _moved(path).exists(), "файл переноса не забран"


def test_the_gateway_set_of_4_2_carries_its_menu_and_history_over(tmp_path):
    path = _restore("gateway_host", tmp_path / "bot.db")
    menus = _menus(path)
    assert menus, "в наборе нет меню — проверять нечего"
    db, report = _migrated(path)
    db.close()
    st = store.for_base(str(path))
    assert st.get_nav_message_id(menus[0]["chat_id"]) == menus[0]["nav_message_id"]
    assert st.pop_nav_history(menus[0]["chat_id"]) == [menus[0]["nav_message_id"]]
    assert report.steps[1].counts[s002.TABLE].before == len(menus)


def test_a_break_after_the_file_loses_nothing_and_the_repeat_doubles_nothing(tmp_path, monkeypatch):
    path = tmp_path / "bot.db"
    _at_step_one(path)
    real = state.delete_prefix

    def broken(con, prefix, **kw):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(state, "delete_prefix", broken)
    db = Database(str(path))
    try:
        with pytest.raises(StepFailedError):
            db.migrate_schema()
    finally:
        db.close()
    first = _moved(path).read_text(encoding="utf-8")
    assert _base_rows(path) == (len(ROWS), sorted(KEYS)), "строки ушли из базы, а шаг не прошёл"
    con = sqlite3.connect(str(path))
    assert migrate.user_version(con) == 1
    con.close()
    monkeypatch.setattr(state, "delete_prefix", real)
    _migrated(path)[0].close()
    assert _moved(path).read_text(encoding="utf-8") == first, "повтор шага выписал не то же самое"
    st = store.for_base(str(path))
    assert st.pop_content_msg_ids(5550001) == [118, 119] and st.pop_nav_history(5550001) == [100, 110, 120]


def test_the_file_is_written_whole_next_to_the_base_without_leftovers(tmp_path):
    path = tmp_path / "bot.db"
    _at_step_one(path)
    _migrated(path)[0].close()
    left = sorted(p.name for p in tmp_path.iterdir() if not p.name.startswith("bot.db"))
    assert left == ["ui-4.2.json"], left


@pytest.mark.parametrize("name", ["users", "clean"])
def test_a_base_without_traces_gets_no_file(name, tmp_path):
    path = _restore(name, tmp_path / "bot.db")
    assert not _menus(path)
    _migrated(path)[0].close()
    assert not _moved(path).exists()


def test_a_fresh_base_gets_no_file(tmp_path):
    db = Database(str(tmp_path / "bot.db"))
    try:
        db.init_schema()
    finally:
        db.close()
    assert not _moved(tmp_path / "bot.db").exists()


def test_a_base_without_a_file_on_disk_and_with_traces_fails_the_step(tmp_path):
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE ui_state (chat_id INTEGER PRIMARY KEY, nav_message_id INTEGER, content_msg_ids TEXT)")
    con.execute("INSERT INTO ui_state VALUES (1, 2, NULL)")
    from awgbot.agent.kernel import tables
    tables.ensure_state(con)
    with pytest.raises(RuntimeError):
        s002.run(con, migrate.Ctx(number=2, log=logging.getLogger("awgbot.kernel")))
    assert con.execute("SELECT COUNT(*) FROM ui_state").fetchone()[0] == 1
