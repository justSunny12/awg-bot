"""awg-bot.sh: что возвращённая база знает об обновлении, с которого её сняли.

Снимок снимается во второй половине обновления, когда агент уже записал в базу
отметку ожидания итога (`update_pending`) и ход набора с отметкой шага сервера
(`fleet_target`). Прежний код читал их как своё текущее обновление: после
намеренного `awg-bot rollback` — «не обновился до …» и «набор откатился: сервер
не обновился» с «🔁 Повторить»; после отката набора — «сервер не применил
ступень» вместо настоящей причины. Теперь возврат приводит их к тому, что было:
`rollback` — обновления нет (отметки нет, идущий ход снят, законченный остаётся);
сторож — отметки нет (исход называет метка отката, ход разбирает прежний процесс
по ней); откат набора — ход нынешней базы с причинами словами.

Пишет вход возвращённого кода: у кода с агентом — шов состояния ядра агента, у
кода до него (4.2.0) — запись состояния слияния резервной копии; вход 4.2.0 берётся
из тега. Обвязка — tests/unit/test_rollback_host_state.py (_Net: прежнее окружение
с настоящим Python).
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

from tests.unit.test_rollback_host_state import _database, _from_tag, _Net
from tests.unit.test_update_guard import _exe
from tests.unit.test_update_prev_data import _held  # noqa: F401 — та же обвязка удержания

pytestmark = pytest.mark.unit

RUNNING = {"id": "DUMMY1", "tag": "v5.0.0", "state": "running", "steps": [["main", "v5.0.0"]], "undo": 0,
           "server": {"kind": "apply", "want": "v5.0.0", "proc": "DUMMY", "at": "2026-11-11T12:00:00+03:00"},
           "msg": [1, 2]}
DONE = {"id": "DUMMY0", "tag": "v4.2.0", "state": "done", "steps": [], "msg": [1, 1]}

# Вход кода с агентом: шов состояния ядра агента (ключ → своя таблица; здесь одна)
KERNEL_STATE = '''def get(con, key):
    row = con.execute("SELECT value FROM st_updates WHERE key = ?", (key,)).fetchone()
    return None if row is None else row[0]


def put(con, key, value):
    con.execute("INSERT INTO st_updates (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
'''
WORDS = '''class Words:
    def stored(self, value):
        return "DUMMY words of " + value["why"]
'''


def _tag_entry() -> str:
    """Запись состояния слияния резервной копии выпуска 4.2.0 — из тега, только две функции."""
    text = _from_tag("v4.2.0", "awgbot/domain/backup/merge/data.py")
    out = []
    for name in ("_state_get", "_state_put"):
        start = text.index(f"def {name}(con")
        end = text.index("\ndef ", start + 1)
        out.append(text[start:end].rstrip() + "\n")
    assert out[0].startswith("def _state_get(con, key: str, schema: str = \"main\"):"), out[0][:80]
    assert out[1].startswith("def _state_put(con, key: str, value) -> None:"), out[1][:80]
    return "\n\n".join(out)


def _put(path: Path, table: str, **keys: object) -> None:
    con = sqlite3.connect(path)
    try:
        con.execute(f"CREATE TABLE IF NOT EXISTS {table} (key TEXT PRIMARY KEY, value TEXT)")
        for k, v in keys.items():
            con.execute(f"INSERT OR REPLACE INTO {table} VALUES (?, ?)", (k, v if isinstance(v, str) else json.dumps(v)))
        con.commit()
    finally:
        con.close()


def _get(path: Path, table: str, key: str):
    con = sqlite3.connect(path)
    try:
        row = con.execute(f"SELECT value FROM {table} WHERE key = ?", (key,)).fetchone()
    finally:
        con.close()
    return None if row is None else row[0]


def _host(tmp_path, *, entry: str, run: dict) -> _Net:
    """Сервер до второй половины 4.2.0 → 5.0.0: в базе — отметка ожидания итога и ход набора.
    `entry` — какой вход у прежнего кода: «tag» (4.2.0) или «kernel» (код с агентом)."""
    host = _Net(tmp_path)
    db = host.data / "bot.db"
    _database(db, pair=False)
    old = host.inst / ".prev-code" / "awgbot"
    if entry == "tag":
        _put(db, "server_state", update_pending="v5.0.0", fleet_target=run)
        (old / "domain" / "backup" / "merge").mkdir(parents=True)
        (old / "domain" / "backup" / "merge" / "data.py").write_text(_tag_entry(), encoding="utf-8")
    else:
        _put(db, "st_updates", update_pending="v5.0.0", fleet_target=run)
        (old / "agent" / "kernel").mkdir(parents=True)
        (old / "agent" / "kernel" / "state.py").write_text(KERNEL_STATE, encoding="utf-8")
    host.before = host.state(host.inst / ".prev-code", host.env_old)
    return host


def _table(entry: str) -> str:
    return "server_state" if entry == "tag" else "st_updates"


@pytest.mark.parametrize("entry", ["tag", "kernel"])
def test_a_rollback_leaves_no_update_in_the_returned_database(tmp_path, entry):
    host = _host(tmp_path, entry=entry, run=RUNNING)
    host.updated()
    host.live()
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    db, t = host.data / "bot.db", _table(entry)
    assert _get(db, t, "update_pending") == "", "отметка ожидания итога вернулась с базой"
    assert _get(db, t, "fleet_target") == "", "идущий ход набора вернулся с базой"
    assert "отметки обновления" not in r.stderr, r.stderr


def test_a_rollback_keeps_a_finished_run_as_history(tmp_path):
    host = _host(tmp_path, entry="tag", run=DONE)
    host.updated()
    host.live()
    assert host.rollback().returncode == 0
    assert json.loads(_get(host.data / "bot.db", "server_state", "fleet_target")) == DONE


def test_the_guard_clears_the_pending_mark_and_leaves_the_run_to_its_mark(tmp_path):
    host = _host(tmp_path, entry="tag", run=RUNNING)
    host.post_update()
    host.live()
    host.guard()
    db = host.data / "bot.db"
    assert host.whose() == "old" and (host.data / "update-rolled-back").exists()
    assert _get(db, "server_state", "update_pending") == ""
    assert json.loads(_get(db, "server_state", "fleet_target")) == RUNNING, "ход разбирает метка отката, не возврат"


def _live_new_database(host: _Net, run: dict) -> None:
    """Новая версия поработала: её база — своей схемы, ход набора откатывается по причине шлюза."""
    db = host.data / "bot.db"
    for p in host.data.glob("bot.db*"):
        p.unlink()
    _put(db, "st_updates", update_pending="", fleet_target=run)
    new = host.inst / "awgbot"
    (new / "agent" / "kernel").mkdir(parents=True)
    (new / "agent" / "kernel" / "state.py").write_text(KERNEL_STATE, encoding="utf-8")
    (new / "domain" / "fleet").mkdir(parents=True)
    (new / "domain" / "fleet" / "words.py").write_text(WORDS, encoding="utf-8")
    (host.env_new / "bin" / "python").unlink()
    _exe(host.env_new / "bin" / "python", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')


def test_the_revert_of_the_set_carries_the_run_with_its_reason(tmp_path):
    host = _host(tmp_path, entry="tag", run=RUNNING)
    host.post_update(hold=True)
    host.mark(host.new)
    host.guard("--alive")
    live = {**RUNNING, "state": "rolling_back", "failed_on": 1, "undo": 0, "main_undone": True,
            "reason": {"why": "gw_no_answer"}, "reason_main": {"why": "server_not_back"},
            "server": {"kind": "revert", "want": "4.2.0", "proc": "DUMMY2", "at": "2026-11-11T12:30:00+03:00"}}
    _live_new_database(host, live)
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_revert")
    assert r.returncode == 0, r.stdout + r.stderr
    db = host.data / "bot.db"
    got = json.loads(_get(db, "server_state", "fleet_target"))
    assert got == {**live, "reason": "DUMMY words of gw_no_answer", "reason_main": "DUMMY words of server_not_back"}
    assert _get(db, "server_state", "update_pending") == ""


def test_a_run_that_cannot_be_read_leaves_the_returned_one_and_says_so(tmp_path):
    host = _host(tmp_path, entry="tag", run=RUNNING)
    host.post_update(hold=True)
    host.mark(host.new)
    host.guard("--alive")
    host.live()                                           # база новой версии не читается
    r = host.run("__update_revert")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ход набора не прочитан из нынешней базы" in r.stderr
    assert json.loads(_get(host.data / "bot.db", "server_state", "fleet_target")) == RUNNING


def test_the_current_code_has_the_entries_the_carry_and_the_return_call():
    """Вход кода с агентом: шов состояния `get(con, key)` / `put(con, key, value)`;
    слова причин — `Words().stored(причина)`."""
    import inspect

    from awgbot.agent.kernel import state
    from awgbot.domain.fleet.words import Words
    assert list(inspect.signature(state.get).parameters)[:2] == ["con", "key"]
    assert list(inspect.signature(state.put).parameters)[:3] == ["con", "key", "value"]
    assert isinstance(Words().stored({"why": "gw_no_answer"}), str)
