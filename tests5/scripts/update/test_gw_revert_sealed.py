"""awg-bot.sh: шлюз возвращается следом за сервером по его слову — `__update_revert --to <версия>`.

Удержания и сторожа нет (обновление зафиксировано), а сервер вернул парк: у шлюза источник
возврата — зафиксированный снимок данных, только с названной версией и только у роли «шлюз».
Снимок новее названной версии — не туда; шлюз, подключённый после снимка, — код 2 (возврат
снял бы обвязку целиком); срок снимка источник не судит. `--check` — тот же выбор без
действий; аргументы не по форме — код 1, ничего не тронуто.

Возвращённая база снята во второй половине обновления: в ней команда сервера ещё
«ставится». Запись команды нынешней базы переносится в возвращённую — через журнал
возврата, так что и оборванный возврат доводится с ней.

Цена ошибки: сервер, вернувший себе свой снимок мимо человека; шлюз на версии новее
сервера или без обвязки; шлюз, ответивший серверу «не обновился» вместо «возвращён».
Скрипт настоящий целиком (обвязка — test_update_boot_iface_starting._Gw).
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path

import pytest

from tests5.scripts.update.test_return_settle import _cut, _start
from tests5.scripts.update.test_rollback_gw_files import _connected_later
from tests5.scripts.update.test_rollback_host_state import _Net
from tests5.scripts.update.test_update_boot_iface_starting import _Gw
from tests5.scripts.update.test_update_guard import _exe
from tests5.scripts.update.test_update_prev_data import OLD

pytestmark = pytest.mark.unit

# Шов состояния ядра агента: ключ команды шлюза — в своей таблице, прочие — в таблице обновлений
KERNEL_STATE = '''_HOME = {"cmd": "st_gw_upd"}


def _t(key):
    return _HOME.get(key, "st_updates")


def get(con, key):
    row = con.execute(f"SELECT value FROM {_t(key)} WHERE key = ?", (key,)).fetchone()
    return None if row is None else row[0]


def put(con, key, value):
    con.execute(f"INSERT INTO {_t(key)} (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
'''
APPLYING = {"id": "DUMMY1", "target": "v5.1.0", "prev": f"v{OLD}", "state": "applying", "why": "fleet"}
REVERTING = {**APPLYING, "state": "reverting", "revert_to": f"v{OLD}", "id": "DUMMY2"}


def _db(path: Path, cmd: dict) -> None:
    for p in path.parent.glob("bot.db*"):
        p.unlink()
    con = sqlite3.connect(path)
    try:
        for t in ("st_updates", "st_gw_upd"):
            con.execute(f"CREATE TABLE {t} (key TEXT PRIMARY KEY, value TEXT)")
        con.execute("INSERT INTO st_gw_upd VALUES ('cmd', ?)", (json.dumps(cmd, sort_keys=True),))
        con.commit()
    finally:
        con.close()


def _cmd(host) -> dict:
    con = sqlite3.connect(host.data / "bot.db")
    try:
        row = con.execute("SELECT value FROM st_gw_upd WHERE key = 'cmd'").fetchone()
    finally:
        con.close()
    return json.loads(row[0])


def _state_module(code: Path, text: str = KERNEL_STATE) -> None:
    (code / "awgbot" / "agent" / "kernel").mkdir(parents=True, exist_ok=True)
    (code / "awgbot" / "agent" / "kernel" / "state.py").write_text(text, encoding="utf-8")


def _sealed(host, *, live_reads: bool = True, old_state: str = KERNEL_STATE):
    """Обновление 5.0.0 → 5.1.0 прошло и зафиксировано (снимок с командой «ставится»); новая
    версия поработала и получила от сервера команду возврата. live_reads — новый код читает базу."""
    _db(host.data / "bot.db", APPLYING)
    _state_module(host.inst / ".prev-code", old_state)
    host.before = host.state(host.inst / ".prev-code", host.env_old)
    host.updated()
    _db(host.data / "bot.db", REVERTING)
    if live_reads:
        _state_module(host.inst)
        (host.env_new / "bin" / "python").unlink()
        _exe(host.env_new / "bin" / "python", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    host.calls.write_text("", encoding="utf-8")
    return host


def _untouched(host) -> None:
    assert host.whose() == "new" and (host.snap / "meta").exists()
    assert _cmd(host) == REVERTING
    assert not (host.rootdir / "prev-return").exists()


# ── источник ─────────────────────────────────────────────────────────────────

def test_a_gateway_goes_back_by_the_sealed_snapshot_and_keeps_the_server_command(tmp_path):
    host = _sealed(_Gw(tmp_path))
    r = host.run("__update_revert", "--to", OLD)
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.whose() == "old" and not host.snap.exists()
    assert _cmd(host) == REVERTING, "команда сервера не перенесена в возвращённую базу"
    assert "команда сервера" not in r.stderr, r.stderr


@pytest.mark.parametrize("argv", [("--check", "--to", OLD), ("--to", OLD, "--check")], ids=["check-first", "to-first"])
def test_the_check_answers_yes_and_touches_nothing(tmp_path, argv):
    host = _sealed(_Gw(tmp_path))
    assert host.run("__update_revert", *argv).returncode == 0
    _untouched(host)


@pytest.mark.parametrize("to", ["5.1.0", "5.0.0.1", "5.0.2"])
def test_a_snapshot_not_newer_than_the_named_version_is_a_source(tmp_path, to):
    host = _sealed(_Gw(tmp_path))
    assert host.run("__update_revert", "--check", "--to", to).returncode == 0


@pytest.mark.parametrize("to", ["4.9.9", "4.9.99.1", "3.9.0"])
def test_a_snapshot_newer_than_the_named_version_is_no_source(tmp_path, to):
    host = _sealed(_Gw(tmp_path))
    assert host.run("__update_revert", "--check", "--to", to).returncode == 2
    assert host.run("__update_revert", "--to", to).returncode == 2
    _untouched(host)


@pytest.mark.parametrize("argv", [(), ("--check",)], ids=["revert", "check"])
def test_without_a_named_version_the_sealed_snapshot_is_no_source(tmp_path, argv):
    host = _sealed(_Gw(tmp_path))
    assert host.run("__update_revert", *argv).returncode == 2
    _untouched(host)


@pytest.mark.parametrize("check", [True, False], ids=["check", "revert"])
def test_a_server_never_takes_its_sealed_snapshot_by_the_service_entry(tmp_path, check):
    """Свой зафиксированный снимок сервер отдаёт только человеку (`awg-bot rollback`)."""
    host = _sealed(_Net(tmp_path))
    r = host.run("__update_revert", *(["--check"] if check else []), "--to", OLD)
    assert r.returncode == 2, r.stdout + r.stderr
    _untouched(host)


def test_the_age_of_the_snapshot_is_not_judged_by_the_source(tmp_path):
    host = _sealed(_Gw(tmp_path))
    meta = host.snap / "meta"
    meta.write_text(re.sub(r"(?m)^DONE=.*$", "DONE=1", meta.read_text(encoding="utf-8")), encoding="utf-8")
    assert host.run("__update_revert", "--check", "--to", OLD).returncode == 0
    r = host.run("__update_revert", "--to", OLD)
    assert r.returncode == 0 and host.whose() == "old", r.stdout + r.stderr


def test_a_gateway_joined_after_the_snapshot_has_nothing_to_go_back_to(tmp_path):
    host = _connected_later(tmp_path, sealed=True)
    before = host.gw_files()
    assert host.run("__update_revert", "--check", "--to", OLD).returncode == 2
    r = host.run("__update_revert", "--to", OLD)
    assert r.returncode == 2, r.stdout + r.stderr
    assert host.whose() == "new" and (host.snap / "meta").exists() and host.gw_files() == before
    assert not any(c.startswith("gw-setup") for c in host.log()), "обвязка тронута"


def test_without_any_snapshot_the_check_says_no(tmp_path):
    host = _Gw(tmp_path)
    assert not (host.inst / ".prev-data").exists()
    assert host.run("__update_revert", "--check", "--to", OLD).returncode == 2


@pytest.mark.parametrize("argv", [("--to",), ("--to", "v4.2.0"), ("--to", "4.2"), ("--to", "4.2.0.1.2"),
                                  ("--check", "--to"), ("--bogus",), ("--to", "--check")],
                         ids=lambda a: " ".join(a) if isinstance(a, tuple) else a)
def test_arguments_out_of_shape_are_refused_with_nothing_touched(tmp_path, argv):
    host = _sealed(_Gw(tmp_path))
    r = host.run("__update_revert", *argv)
    assert r.returncode == 1, r.stdout + r.stderr
    _untouched(host)
    assert host.log() == [], host.log()


# ── перенос команды сервера ──────────────────────────────────────────────────

def test_a_return_cut_in_the_middle_is_settled_with_the_server_command(tmp_path):
    host = _sealed(_Gw(tmp_path))
    _cut(host, "prev_host_put", "__update_revert", "--to", OLD)
    journal = (host.rootdir / "prev-return").read_text(encoding="utf-8")
    assert any(ln.startswith("gwcmd {") for ln in journal.splitlines()), journal
    _start(host)
    assert host.whose() == "old" and not (host.rootdir / "prev-return").exists()
    assert _cmd(host) == REVERTING, "доводка потеряла команду сервера"


def test_an_unreadable_server_command_only_warns_and_the_return_goes_on(tmp_path):
    host = _sealed(_Gw(tmp_path), live_reads=False)
    r = host.run("__update_revert", "--to", OLD)
    assert r.returncode == 0 and host.whose() == "old", r.stdout + r.stderr
    assert "команда сервера не прочитана" in r.stderr, r.stderr
    assert _cmd(host) == APPLYING, "без прочитанной записи база — возвращённая как есть"


def test_the_server_command_is_not_taken_on_a_server(tmp_path):
    """Сервер: откат набора по удержанию — журнал без строки команды шлюза."""
    host = _Net(tmp_path)
    host.post_update(hold=True)
    host.mark(host.new)
    host.guard("--alive")
    _db(host.data / "bot.db", REVERTING)
    _state_module(host.inst)
    (host.env_new / "bin" / "python").unlink()
    _exe(host.env_new / "bin" / "python", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    _state_module(host.inst / ".prev-code")
    _cut(host, "prev_host_put", "__update_revert")
    journal = (host.rootdir / "prev-return").read_text(encoding="utf-8")
    assert not any(ln.startswith("gwcmd ") for ln in journal.splitlines()), journal


def _new_code_reads(host) -> None:
    _state_module(host.inst)
    (host.env_new / "bin" / "python").unlink()
    _exe(host.env_new / "bin" / "python", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')


def test_a_held_set_on_a_gateway_goes_back_with_the_server_command_too(tmp_path):
    """Удержание набора со снимком данных у шлюза: возврат по удержанию переносит команду сервера так же."""
    host = _Gw(tmp_path)
    _db(host.data / "bot.db", APPLYING)
    host.post_update(hold=True)
    host.mark(host.new)
    host.guard("--alive")
    _db(host.data / "bot.db", REVERTING)
    _new_code_reads(host)
    _state_module(host.inst / ".hold-code")
    r = host.run("__update_revert")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not host.snap.exists() and not (host.inst / ".hold-code").exists(), r.stdout + r.stderr
    assert _cmd(host) == REVERTING, "команда сервера не перенесена в базу, возвращённую по удержанию"
    assert "команда сервера" not in r.stderr, r.stderr


def test_a_refused_write_of_the_server_command_only_warns_and_the_return_holds(tmp_path):
    """Запись команды в возвращённую базу отказала: строка, возврат состоялся, код 0, база — возвращённая."""
    host = _sealed(_Gw(tmp_path), old_state=KERNEL_STATE + "\n\ndef put(con, key, value):\n    raise OSError('DUMMY')\n")
    r = host.run("__update_revert", "--to", OLD)
    assert r.returncode == 0 and host.whose() == "old", r.stdout + r.stderr
    assert "команда сервера не перенесена" in r.stderr, r.stderr
    assert _cmd(host) == APPLYING
