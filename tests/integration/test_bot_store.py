"""Хранилище бота (`awgbot/bot/store`): свой файл рядом с базой, перенос из прежней базы
файлом переноса, выгрузка и приём, транзакции и подписчики коммита, задание такта у бота.

Цена ошибки: хранилище в файле базы агента — второй писатель мимо ядра; два хранилища
одного файла в процессе — два замка, и «прочитал — решил — записал» затирает соседа; перенос
без отметки — каждое открытие перекладывает старое меню поверх нового; перенос, затирающий
своё, — живое меню чата откатывается к прежнему; коммит хранилища без подписчиков базы —
кэш «кто это» и крючок пакета резерва перестают видеть правки меню; отказ замка, после
которого хранилище не пишет, — меню не гаснут до перезапуска.
"""
from __future__ import annotations

import ast
import datetime as _dt
import json
import logging
import shutil
import sqlite3
import threading
from pathlib import Path

import pytest

from awgbot.bot import store
from awgbot.bot.store import listsnap
from awgbot.common import config
from awgbot.infra.db import Database
from awgbot.util import timeutil
from tests import statesql, uikit

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "tests" / "fixtures" / "ui-4.2.sample.json"
T0 = _dt.datetime(2026, 11, 5, 12, 0, 0, tzinfo=config.TZ)
CHAT, OTHER = 5550001, 5550002


@pytest.fixture()
def clock(monkeypatch):
    monkeypatch.setattr(timeutil, "now", lambda: T0)


def _counts(st: store.Store) -> dict[str, int]:
    with st.files.read() as c:
        return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("nav", "content", "nav_history", "list_snap", "list_msg")}


def _sample_counts(data: dict) -> dict[str, int]:
    state = data["state"]
    return {
        "nav": len(data["ui_state"]),
        "content": sum(len(json.loads(r["content_msg_ids"] or "[]")) for r in data["ui_state"]),
        "nav_history": sum(len(json.loads(v)) for k, v in state.items() if k.startswith("nav_history:")),
        "list_snap": sum(1 for k in state if k.startswith("list_snap:") and not k.startswith("list_snap:m:")),
        "list_msg": sum(1 for k in state if k.startswith("list_snap:m:")),
    }


# ── где лежит и сколько объектов ────────────────────────────────────────────

def test_the_store_lies_next_to_the_base_and_is_one_object_per_file(tmp_path):
    assert store.paths_for_base(tmp_path / "bot.db") == (str(tmp_path / "ui.db"), str(tmp_path / "ui-4.2.json"))
    assert store.paths_for_base(tmp_path / "gw.db") == (str(tmp_path / "gw.ui.db"), str(tmp_path / "gw.ui-4.2.json"))
    a = store.for_base(str(tmp_path / "bot.db"))
    assert store.for_base(tmp_path / "sub" / ".." / "bot.db") is a, "второй объект на тот же файл — второй замок"

    class _Svc:
        db = Database(str(tmp_path / "bot.db"))
    assert store.of(_Svc()) is a
    assert store.for_base(str(tmp_path / "gw.db")) is not a, "две базы в одном каталоге делят хранилище"


def test_resolving_the_store_opens_no_file(tmp_path):
    store.for_base(str(tmp_path / "bot.db"))
    assert not (tmp_path / "ui.db").exists(), "файл создан до первого обращения"


def test_ui_traces_never_reach_the_agent_base(db, clock):
    """Следы интерфейса — в своём файле: в базе агента нет ни строки меню, ни ключа снимка."""
    db.nav_touch(CHAT, 10)
    db.add_content_msg_id(CHAT, 11)
    key = db.list_snap_keep(CHAT, "admin", "t", ["a", "b"])
    db.list_msg_put(CHAT, 12, timeutil.now_iso(), f"x list-snap-{key}", "", [key], None)
    con = db._connection()
    assert con.execute("SELECT COUNT(*) FROM ui_state").fetchone()[0] == 0
    assert [k for k in statesql.keys(con) if k.startswith(("list_snap:", "nav_history:"))] == []
    st = uikit.of(db)
    assert st.get_nav_message_id(CHAT) == 10 and st.pop_content_msg_ids(CHAT) == [11]
    assert st.list_snap_get(key, CHAT)["rows"] == ["a", "b"] and st.list_msg_get(CHAT, 12)["keys"] == [key]


# ── живое меню, история, служебные ──────────────────────────────────────────

def test_nav_touch_returns_the_previous_menu_and_keeps_thirty_unique_in_history(tmp_path):
    st = store.Store(str(tmp_path / "ui.db"))
    assert st.nav_touch(1, 100) is None and st.nav_touch(1, 101) == 100 and st.nav_touch(1, 101) == 101
    for mid in range(102, 140):
        st.nav_touch(1, mid)
    ids = st.pop_nav_history(1)
    assert len(ids) == 30 and ids == list(range(110, 140)), ids
    assert st.pop_nav_history(1) == [] and st.get_nav_message_id(1) == 139
    st.set_nav_message_id(1, None)
    assert st.get_nav_message_id(1) is None


def test_content_ids_keep_the_order_skip_repeats_and_go_one_by_one(tmp_path):
    st = store.Store(str(tmp_path / "ui.db"))
    for mid in (5, 3, 5, 4):
        st.add_content_msg_id(7, mid)
    st.add_content_msg_id(8, 9)
    st.remove_content_msg_id(7, 3)
    st.remove_content_msg_id(7, 42)                       # не было — ничего
    assert st.pop_content_msg_ids(7) == [5, 4] and st.pop_content_msg_ids(7) == []
    assert st.pop_content_msg_ids(8) == [9]


def test_history_from_many_threads_loses_nothing(tmp_path):
    st = store.Store(str(tmp_path / "ui.db"))
    start = threading.Barrier(8)

    def run(base: int) -> None:
        start.wait()
        for i in range(3):
            st.nav_touch(1, base + i)
            st.add_content_msg_id(1, base + i)
    threads = [threading.Thread(target=run, args=(n * 10,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(st.pop_nav_history(1)) == sorted(n * 10 + i for n in range(8) for i in range(3))
    assert len(st.pop_content_msg_ids(1)) == 24


# ── транзакции, замок, подписчики ───────────────────────────────────────────

def test_after_a_refused_write_lock_the_store_commits_as_before(tmp_path):
    """Замок записи держит чужое соединение — операция отказывает, ничего не записав;
    замок отпущен — следующая запись проходит обычным коммитом."""
    st = store.Store(str(tmp_path / "ui.db"), busy_ms=50)
    st.nav_touch(1, 10)
    other = sqlite3.connect(st.path, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    with pytest.raises(sqlite3.OperationalError):
        st.nav_touch(1, 11)
    other.execute("ROLLBACK")
    other.close()
    assert st.get_nav_message_id(1) == 10
    assert st.nav_touch(1, 12) == 10 and st.get_nav_message_id(1) == 12
    assert st.pop_nav_history(1) == [10, 12]


def test_a_nested_transaction_is_part_of_the_outer_one(tmp_path):
    st = store.Store(str(tmp_path / "ui.db"))
    kinds: list[str] = []
    st.on_commit(kinds.append)
    with pytest.raises(RuntimeError):
        with st.files.tx():
            st.nav_touch(1, 10)
            st.add_content_msg_id(1, 11)
            raise RuntimeError("стоп")
    assert st.get_nav_message_id(1) is None and st.pop_content_msg_ids(1) == []
    kinds.clear()
    with st.files.tx():
        st.nav_touch(1, 10)
        st.list_snap_keep(1, "admin", "t", ["a"])
    assert kinds == [store.DATA], kinds


def test_commit_kinds_are_the_former_ones(tmp_path, clock):
    """Меню и служебные — данные; снимки, записи сообщений и снятие истории — счётчики."""
    st = store.Store(str(tmp_path / "ui.db"))
    kinds: list[str] = []
    st.on_commit(kinds.append)
    st.nav_touch(1, 10)
    st.set_nav_message_id(1, 11)
    st.add_content_msg_id(1, 12)
    st.pop_content_msg_ids(1)
    assert kinds == [store.DATA] * 4, kinds
    kinds.clear()
    key = st.list_snap_keep(1, "admin", "t", ["a"])
    st.list_msg_put(1, 20, timeutil.now_iso(), f"x list-snap-{key}", "", [key], None)
    st.pop_nav_history(1)
    assert kinds and set(kinds) == {store.COUNTERS}, kinds


def test_a_failing_subscriber_does_not_break_the_write(tmp_path):
    st = store.Store(str(tmp_path / "ui.db"))

    def bad(_kind):
        raise RuntimeError("подписчик")
    st.on_commit(bad)
    st.nav_touch(1, 10)
    assert st.get_nav_message_id(1) == 10


def test_a_store_commit_reaches_the_subscribers_of_its_base(db, clock):
    """Пока следы лежали в базе, их запись была её коммитом: крючок пакета резерва видел
    её с видом транзакции, кэш «кто это» сбрасывался. Так и осталось."""
    from awgbot.agent import access_cache
    seen: list[str] = []
    db.set_commit_hook(seen.append)
    access_cache.put(4242, "admin", None)
    uikit.of(db).set_nav_message_id(CHAT, 5)
    assert seen == [store.DATA] and access_cache.get(4242) is None
    uikit.of(db).list_snap_keep(CHAT, "admin", "t", ["a"])
    assert seen[-1] == store.COUNTERS


def test_a_gone_base_unsubscribes_itself(tmp_path):
    import gc
    from awgbot.common import uiport
    path = str(tmp_path / "bot.db")
    d = Database(path)
    st = store.for_base(path)
    assert len(uiport.listeners(st.path)) == 1
    del d
    gc.collect()
    st.nav_touch(1, 10)                                   # подписчик видит, что базы нет, и уходит
    assert uiport.listeners(st.path) == ()


# ── перенос из прежней базы ─────────────────────────────────────────────────

def _base_dir(tmp_path) -> tuple[Path, store.Store]:
    shutil.copy(SAMPLE, tmp_path / "ui-4.2.json")
    return tmp_path / "ui-4.2.json", store.for_base(str(tmp_path / "bot.db"))


def test_the_first_open_takes_the_sample_transfer_file_whole(tmp_path, clock):
    moved, st = _base_dir(tmp_path)
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    assert st.get_nav_message_id(CHAT) == 120
    assert not moved.exists(), "файл переноса не удалён"
    assert _counts(st) == _sample_counts(data) == {"nav": 3, "content": 2, "nav_history": 4, "list_snap": 3,
                                                   "list_msg": 1}
    assert st.pop_content_msg_ids(CHAT) == [118, 119]
    assert st.pop_nav_history(CHAT) == [100, 110, 120]
    assert st.get_nav_message_id(OTHER) is None and st.get_nav_message_id(-1001234567890) == 77
    assert st.list_snap_get("aaaaaaaaa1", CHAT)["msg"] == 120
    assert st.list_snap_get("aaaaaaaaa2", CHAT) == {"stale": True, "at": "2026-10-01T10:00:00+03:00",
                                                     "why": "evicted"}
    assert st.list_snap_get("aaaaaaaaa3", OTHER)["rows"] == ["<code>r9.example</code>"], "снимок 4.1.0 не читается"
    assert st.list_snap_get("aaaaaaaaa1", OTHER) is None, "снимок открылся из чужого чата"
    assert st.list_msg_get(CHAT, 120)["keys"] == ["aaaaaaaaa1"]
    with st.files.read() as c:
        assert c.execute("SELECT value FROM meta WHERE key = 'transfer:ui-4.2.json'").fetchone()[0] == timeutil.now_iso()


def test_a_second_start_changes_nothing_even_when_the_file_comes_back(tmp_path, clock):
    moved, st = _base_dir(tmp_path)
    st.nav_touch(CHAT, 121)                               # бот работал после переноса
    before = st.export(full=True)
    shutil.copy(SAMPLE, moved)                            # удаление не дошло до диска — файл на месте
    assert st.get_nav_message_id(CHAT) == 121
    assert st.export(full=True) == before and not moved.exists()


def test_the_transfer_keeps_what_the_store_already_has(tmp_path, clock):
    st = store.for_base(str(tmp_path / "bot.db"))
    st.nav_touch(CHAT, 500)
    st.add_content_msg_id(CHAT, 501)
    shutil.copy(SAMPLE, tmp_path / "ui-4.2.json")
    assert st.get_nav_message_id(CHAT) == 500, "перенос затёр живое меню"
    assert st.pop_content_msg_ids(CHAT) == [501]
    assert st.pop_nav_history(CHAT) == [500]
    assert st.get_nav_message_id(-1001234567890) == 77, "чатов, которых не было, перенос не дал"


@pytest.mark.parametrize("body", ["{не json", json.dumps({"format": "x"}), json.dumps({"format": "awg-bot-ui/1",
                                                                                        "ui_state": {}})])
def test_an_unreadable_transfer_file_is_left_for_analysis_and_the_store_works(tmp_path, clock, caplog, body):
    (tmp_path / "ui-4.2.json").write_text(body, encoding="utf-8")
    st = store.for_base(str(tmp_path / "bot.db"))
    with caplog.at_level(logging.ERROR, logger="awgbot.db"):
        st.nav_touch(CHAT, 1)
        st.nav_touch(CHAT, 2)
    assert (tmp_path / "ui-4.2.json").exists(), "нечитаемый файл удалён — разобрать нечего"
    assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 1, "строка журнала на каждое открытие"
    assert _counts(st)["nav"] == 1 and st.get_nav_message_id(CHAT) == 2
    with st.files.read() as c:
        assert str(c.execute("SELECT value FROM meta").fetchone()[0]).startswith("bad:")


def test_the_transfer_of_a_4_2_base_carries_every_record(tmp_path, clock):
    """Перенос с базы прежнего выпуска: строки `ui_state` и ключи `nav_history:` / `list_snap:`
    общей таблицы состояния выписаны дословно (видом файла переноса) — в хранилище их столько же."""
    src = sqlite3.connect(":memory:")
    src.executescript((ROOT / "tests" / "fixtures" / "db420" / "gateway_host" / "base.sql").read_text(encoding="utf-8"))
    rows = [{"chat_id": c, "nav_message_id": n, "content_msg_ids": ids}
            for c, n, ids in src.execute("SELECT chat_id, nav_message_id, content_msg_ids FROM ui_state")]
    state = {k: v for k, v in src.execute("SELECT key, value FROM server_state")
             if k.startswith(("nav_history:", "list_snap:"))}
    assert rows and state, "в образце прежней базы нет следов интерфейса — проверять нечего"
    data = {"format": "awg-bot-ui/1", "ui_state": rows, "state": state}
    (tmp_path / "ui-4.2.json").write_text(json.dumps(data), encoding="utf-8")
    st = store.for_base(str(tmp_path / "bot.db"))
    assert _counts(st) == _sample_counts(data)
    assert st.get_nav_message_id(rows[0]["chat_id"]) == rows[0]["nav_message_id"]


# ── выгрузка и приём ────────────────────────────────────────────────────────

def test_a_full_export_loads_into_an_empty_store_unchanged(tmp_path, clock):
    _moved, a = _base_dir(tmp_path)
    b = store.Store(str(tmp_path / "b.db"))
    got = b.load(a.export(full=True))
    assert got == _counts(a)
    assert b.export(full=True) == a.export(full=True)


def test_the_short_export_is_what_the_guest_got_before(tmp_path, clock):
    """В пакет резерва прежде ехали меню и служебные сообщения чатов — без истории, снимков и записей."""
    _moved, a = _base_dir(tmp_path)
    short = a.export()
    assert short["state"] == {} and {r["chat_id"] for r in short["ui_state"]} == {CHAT, OTHER, -1001234567890}
    assert next(r for r in short["ui_state"] if r["chat_id"] == CHAT)["content_msg_ids"] == "[118, 119]"


def test_load_replace_takes_the_chats_of_the_export_and_keeps_the_others(tmp_path):
    a, b = store.Store(str(tmp_path / "a.db")), store.Store(str(tmp_path / "b.db"))
    a.set_nav_message_id(1, 999)
    a.add_content_msg_id(1, 1)
    b.set_nav_message_id(1, 111)
    b.add_content_msg_id(1, 7)
    b.set_nav_message_id(2, 5)
    b.load(a.export())
    assert b.get_nav_message_id(1) == 111, "приём без замены затёр своё"
    b.load(a.export(), replace=True)
    assert b.get_nav_message_id(1) == 999 and b.get_nav_message_id(2) == 5
    assert b.pop_content_msg_ids(1) == [1]


def test_load_refuses_a_foreign_format_and_writes_nothing(tmp_path):
    st = store.Store(str(tmp_path / "ui.db"))
    with pytest.raises(ValueError):
        st.load({"format": "other", "ui_state": [{"chat_id": 1, "nav_message_id": 2}]})
    assert st.get_nav_message_id(1) is None


# ── прежние пути и задание такта ────────────────────────────────────────────

def test_the_former_paths_lead_to_the_store(db, clock, monkeypatch):
    """Прежний путь снимков отдаёт примесь базы и тот же параметр /start, что у бота; подмена
    ключа по пакету хранилища доходит до записи через прежние имена базы."""
    from awgbot.infra.db import listsnap as former
    from awgbot.infra.db import nav as former_nav
    assert former.snap_param is listsnap.snap_param and former.ListSnapMixin in type(db).__mro__
    assert former_nav.NAV_HISTORY_CAP == store.nav.NAV_HISTORY_CAP
    monkeypatch.setattr(listsnap, "new_key", lambda: "samekey001")
    assert former.snap_param(db, "test_bot", CHAT, "admin", "t", ["a", "b"]) == "list-snap-samekey001"
    assert uikit.of(db).list_snap_get("samekey001", CHAT)["rows"] == ["a", "b"]
    assert former.snap_param(db, "", CHAT, "admin", "t", ["a"]) == "", "без имени бота снимок записан"


def test_lower_layers_reach_the_store_only_through_the_seam():
    """Нижние слои бота не импортируют: хранилище ставит себя в шов при импорте."""
    from awgbot.common import uiport
    assert uiport._provider is store.for_base


def test_the_nightly_job_lives_with_the_bot_and_keeps_its_terms():
    from awgbot.bot import jobs
    from awgbot.runtime.scheduler import common, listsnap as former
    assert (former.LISTSNAP_JITTER, former.STARTUP_DELAY) == (jobs.LISTSNAP_JITTER, jobs.STARTUP_DELAY)
    assert jobs.MANDATORY == common.MANDATORY
    assert jobs.log.name == "awgbot.runtime.scheduler.listsnap", "строки такта сменили имя журнала"


# Обращения к следам интерфейса через базу сервисов, оставшиеся в боте: файлы, которые
# переводит своя порция (настройки). Перечень закрыт в обе стороны.
_UI_OPS = ("get_nav_message_id", "nav_touch", "set_nav_message_id", "pop_nav_history", "add_content_msg_id",
           "remove_content_msg_id", "pop_content_msg_ids")
LEFT = {
    "awgbot/bot/handlers/settingscore/actions.py": 1,
    "awgbot/bot/handlers/settingscore/values.py": 2,
    "awgbot/bot/sections/email.py": 1,
}


def _db_ui_calls(path: Path) -> int:
    n = 0
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Attribute) and (node.attr in _UI_OPS or node.attr.startswith(("list_msg_", "list_snap_"))):
            v = node.value
            if isinstance(v, ast.Attribute) and v.attr == "db":
                n += 1
    return n


def test_the_bot_goes_to_its_store_and_not_through_the_base():
    found = {}
    for path in sorted((ROOT / "awgbot" / "bot").rglob("*.py")):
        n = _db_ui_calls(path)
        if n:
            found[path.relative_to(ROOT).as_posix()] = n
    assert found == LEFT, found
