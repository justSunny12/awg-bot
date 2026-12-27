"""awg-bot.sh: что возвращённая база знает об обновлении, с которого её сняли.

Снимок снимается во второй половине обновления, когда агент уже записал в базу
отметку ожидания итога (`update_pending`) и ход набора с отметкой шага сервера
(`fleet_target`). Прежний код читал их как своё текущее обновление: после
намеренного `awg-bot rollback` — «не обновился до …» и «набор откатился: сервер
не обновился» с «🔁 Повторить»; после отката набора — «сервер не применил
ступень» вместо настоящей причины. Теперь возврат приводит их к тому, что было:
`rollback` — обновления нет (отметки нет, идущий ход снят, законченный остаётся);
сторож — отметки нет (исход называет метка отката, ход разбирает прежний процесс
по ней); откат набора — ход нынешней базы таким, как хранится.

Пишет вход возвращённого кода — шов состояния ядра агента. Обвязка —
test_rollback_host_state.py (_Net: прежнее окружение с настоящим Python).
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from tests5.kit.arch import ROOT
from tests5.scripts.update.test_rollback_host_state import _database, _Net
from tests5.scripts.update.test_update_guard import _exe

pytestmark = pytest.mark.unit

RUNNING = {"id": "DUMMY1", "tag": "v5.0.1", "state": "running", "steps": [["main", "v5.0.1"]], "undo": 0,
           "server": {"kind": "apply", "want": "v5.0.1", "proc": "DUMMY", "at": "2026-11-11T12:00:00+03:00"},
           "msg": [1, 2]}
DONE = {"id": "DUMMY0", "tag": "v5.0.0", "state": "done", "steps": [], "msg": [1, 1]}

# Вход кода с агентом: шов состояния ядра агента (ключ → своя таблица; здесь одна)
KERNEL_STATE = '''def get(con, key):
    row = con.execute("SELECT value FROM st_updates WHERE key = ?", (key,)).fetchone()
    return None if row is None else row[0]


def put(con, key, value):
    con.execute("INSERT INTO st_updates (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
'''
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


def _host(tmp_path, *, run: dict) -> _Net:
    """Сервер до второй половины 5.0.0 → 5.0.1: в базе — отметка ожидания итога и ход набора;
    у прежнего кода — шов состояния ядра агента."""
    host = _Net(tmp_path)
    db = host.data / "bot.db"
    _database(db)
    _put(db, "st_updates", update_pending="v5.0.1", fleet_target=run)
    old = host.inst / ".prev-code" / "awgbot"
    (old / "agent" / "kernel").mkdir(parents=True, exist_ok=True)
    (old / "agent" / "kernel" / "state.py").write_text(KERNEL_STATE, encoding="utf-8")
    host.before = host.state(host.inst / ".prev-code", host.env_old)
    return host


def test_a_rollback_leaves_no_update_in_the_returned_database(tmp_path):
    host = _host(tmp_path, run=RUNNING)
    host.updated()
    host.live()
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    db, t = host.data / "bot.db", "st_updates"
    assert _get(db, t, "update_pending") == "", "отметка ожидания итога вернулась с базой"
    assert _get(db, t, "fleet_target") == "", "идущий ход набора вернулся с базой"
    assert "отметки обновления" not in r.stderr, r.stderr


@pytest.mark.parametrize("told", ["DUMMY-old-boot", None], ids=["told", "never"])
def test_a_rollback_does_not_announce_a_reboot_that_was_not(tmp_path, told):
    """Отметка сказанной загрузки в снимке прежняя: возвращённый агент объявил бы «перезагрузился» на ровном месте."""
    host = _host(tmp_path, run=DONE)
    db = host.data / "bot.db"
    if told:
        _put(db, "st_updates", host_boot_id=told)
        host.before = host.state(host.inst / ".prev-code", host.env_old)
    host.updated()
    host.live()
    assert host.rollback().returncode == 0
    now = Path("/proc/sys/kernel/random/boot_id")
    if not now.exists():
        pytest.skip("загрузку называет ядро Linux")
    assert _get(db, "st_updates", "host_boot_id") == (now.read_text().strip() if told else None)


def _settle_code() -> str:
    """Код на Python, который возврат исполняет входом возвращённого кода."""
    text = (ROOT / "install" / "lib" / "prevupd.sh").read_text(encoding="utf-8")
    body = text.split("prev_data_updates_settle() {", 1)[1]
    return body.split("prev_code_py_agent -c '", 1)[1].split("' \"$DATA_DIR/bot.db\"", 1)[0]


@pytest.mark.parametrize("broken", [False, True], ids=["whole", "no-health-table"])
def test_the_marks_are_settled_in_the_real_tables_of_the_agent(tmp_path, broken):
    """Настоящий шов состояния и схема агента: ключи лежат в своих таблицах. Сбой отметки загрузки отметкам обновления
    не помеха."""
    db = tmp_path / "bot.db"
    con = sqlite3.connect(db)
    ddl = (ROOT / "tests5" / "arch" / "schema_floor_server.sql").read_text(encoding="utf-8").splitlines()
    con.executescript("\n".join(sorted(ddl, key=lambda line: not line.startswith("CREATE TABLE"))))     # индексы — после
    from awgbot.agent.kernel import state
    for key, value in (("update_pending", "v5.0.1"), ("fleet_target", json.dumps(RUNNING)), ("host_boot_id", "DUMMY-old")):
        state.put(con, key, value)
    if broken:
        con.execute("DROP TABLE st_health")
    con.commit()
    r = subprocess.run([sys.executable, "-c", _settle_code(), str(db), "none", ""], cwd=ROOT, capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.split() == ["pending", "run"], r.stdout + r.stderr
    assert (state.get(con, "update_pending"), state.get(con, "fleet_target")) == ("", "")
    now = Path("/proc/sys/kernel/random/boot_id")
    if not broken and now.exists():
        assert state.get(con, "host_boot_id") == now.read_text().strip()
    con.close()


def test_a_rollback_keeps_a_finished_run_as_history(tmp_path):
    host = _host(tmp_path, run=DONE)
    host.updated()
    host.live()
    assert host.rollback().returncode == 0
    assert json.loads(_get(host.data / "bot.db", "st_updates", "fleet_target")) == DONE


def test_the_guard_clears_the_pending_mark_and_leaves_the_run_to_its_mark(tmp_path):
    host = _host(tmp_path, run=RUNNING)
    host.post_update()
    host.live()
    host.guard()
    db = host.data / "bot.db"
    assert host.whose() == "old" and (host.data / "update-rolled-back").exists()
    assert _get(db, "st_updates", "update_pending") == ""
    assert json.loads(_get(db, "st_updates", "fleet_target")) == RUNNING, "ход разбирает метка отката, не возврат"


def _live_new_database(host: _Net, run: dict) -> None:
    """Новая версия поработала: её база — своей схемы, ход набора откатывается с причинами кодом."""
    db = host.data / "bot.db"
    for p in host.data.glob("bot.db*"):
        p.unlink()
    _put(db, "st_updates", update_pending="", fleet_target=run)
    new = host.inst / "awgbot"
    (new / "agent" / "kernel").mkdir(parents=True)
    (new / "agent" / "kernel" / "state.py").write_text(KERNEL_STATE, encoding="utf-8")
    (host.env_new / "bin" / "python").unlink()
    _exe(host.env_new / "bin" / "python", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')


def test_the_revert_of_the_set_carries_the_run_with_its_reason(tmp_path):
    host = _host(tmp_path, run=RUNNING)
    host.post_update(hold=True)
    host.mark(host.new)
    host.guard("--alive")
    live = {**RUNNING, "state": "rolling_back", "failed_on": 1, "undo": 0, "main_undone": True,
            "reason": {"why": "gw_no_answer"}, "reason_main": {"why": "server_not_back"},
            "server": {"kind": "revert", "want": "5.0.0", "proc": "DUMMY2", "at": "2026-11-11T12:30:00+03:00"}}
    _live_new_database(host, live)
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_revert")
    assert r.returncode == 0, r.stdout + r.stderr
    db = host.data / "bot.db"
    got = json.loads(_get(db, "st_updates", "fleet_target"))
    assert got == live, "ход набора лёг не таким, как хранится"
    assert _get(db, "st_updates", "update_pending") == ""


def test_a_run_that_cannot_be_read_leaves_the_returned_one_and_says_so(tmp_path):
    host = _host(tmp_path, run=RUNNING)
    host.post_update(hold=True)
    host.mark(host.new)
    host.guard("--alive")
    host.live()                                           # база новой версии не читается
    r = host.run("__update_revert")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ход набора не прочитан из нынешней базы" in r.stderr
    assert json.loads(_get(host.data / "bot.db", "st_updates", "fleet_target")) == RUNNING


def test_the_current_code_has_the_entries_the_carry_and_the_return_call():
    """Вход кода с агентом: шов состояния `get(con, key)` / `put(con, key, value)`."""
    import inspect

    from awgbot.agent.kernel import state
    assert list(inspect.signature(state.get).parameters)[:2] == ["con", "key"]
    assert list(inspect.signature(state.put).parameters)[:3] == ["con", "key", "value"]
