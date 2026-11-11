"""awg-bot.sh и инструменты установщика: правки по стендовому проходу обновлений.

- сторож занятости резерва и предупреждение о паре (tools/rsvbusy.py,
  tools/rsvafter.py) отсутствующую базу не создают: слой базы завёл бы пустой
  файл ещё до снимка, и ветка «базы ещё нет» становилась недостижимой; файл без
  единой таблицы обновление считает отсутствующей базой — и для снимка, и для слов;
- метка отката сторожем несёт окно, за которое новая версия не вышла на связь:
  уведомление пишет вернувшийся код, и своё умолчание он назвал бы вместо него;
- дата снимка в терминале — год двумя цифрами и только если он не текущий;
- юнит службы хоста без неё в коде (откат на версию без неё) убирает пустой
  каталог состояния, который systemd заводит перед каждым запуском;
- окружение новой версии, оставленное откатом из ExecStartPre, убирает
  следующая уборка окружений.

Цена ошибки: созданная сторожем пустая база — снимок с ней и слова «переделает
базу», которой нет; «за 10 минут» при окне в 2 — неправда в чате; год в каждой
дате — шум против правила текстов; пустой каталог и окружение — мусор, который
уже никто не уберёт.
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from tests.botscript import flat
from tests.unit.test_cli_script import _extract_func
from tests.unit.test_update_boot_return import NO_BASE_SAID, S_NEW, S_OLD, _Step
from tests.unit.test_update_guard import _Host, _age
from tests.unit.test_update_guard_window import _conf

pytestmark = pytest.mark.unit


# ── база, которой нет ────────────────────────────────────────────────────────

@pytest.mark.parametrize("tool", ["rsvbusy", "rsvafter"])
def test_the_installer_tools_do_not_create_a_missing_base(tmp_path, monkeypatch, tool):
    from awgbot.common import config
    import importlib
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    mod = importlib.import_module(f"tools.{tool}")
    args = ["обновление", "--kind"] if tool == "rsvbusy" else ["5.0.0", "5.0.0"]
    assert mod.main(args) == 0
    assert list(tmp_path.iterdir()) == [], "инструмент установщика завёл файл базы"


def test_a_base_file_without_tables_counts_as_no_base(tmp_path):
    """Пустой файл базы (его оставляло открытие базы слоем, создающим файл) — та же
    «базы ещё нет»: снимок снимается с теми же словами."""
    host = _Step(tmp_path, db=False)
    sqlite3.connect(str(host.data / "bot.db")).close()
    assert (host.data / "bot.db").exists()
    r = host.post_update()
    assert (host.snap / "meta").exists() and host.meta()["PREV"] == S_OLD
    assert NO_BASE_SAID.format(new=S_NEW, old=S_OLD, snap=host.snap) in r.stderr, r.stderr


def _sh(tmp_path: Path, body: str) -> subprocess.CompletedProcess:
    inst = tmp_path / "opt"; (inst / "venv" / "bin").mkdir(parents=True, exist_ok=True)
    py = inst / "venv" / "bin" / "python"
    if not py.exists():
        py.symlink_to(sys.executable)
    prog = "\n".join(["set -euo pipefail", f'INSTALL_DIR="{inst}"; DATA_DIR="{tmp_path}/data"',
                      _extract_func(flat(), "db_schema_read"), body])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=60, env={"PATH": "/usr/bin:/bin"})


def test_the_schema_read_counts_the_tables_without_touching_the_base(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    sqlite3.connect(str(data / "bot.db")).close()
    r = _sh(tmp_path, 'db_schema_read; echo "n=$DB_SCHEMA t=$DB_TABLES"')
    assert r.stdout.strip() == "n=0 t=0", r.stdout + r.stderr
    con = sqlite3.connect(str(data / "bot.db"))
    con.execute("CREATE TABLE a (x)"); con.execute("CREATE TABLE b (x)"); con.execute("PRAGMA user_version = 3")
    con.commit(); con.close()
    was = (data / "bot.db").read_bytes()
    r = _sh(tmp_path, 'db_schema_read; echo "n=$DB_SCHEMA t=$DB_TABLES"')
    assert r.stdout.strip() == "n=3 t=2" and (data / "bot.db").read_bytes() == was, r.stdout + r.stderr
    assert sorted(p.name for p in data.iterdir()) == ["bot.db"]


# ── окно в метке отката ──────────────────────────────────────────────────────

def test_the_rollback_mark_carries_the_window_that_was_set(tmp_path):
    host = _Host(tmp_path)
    _conf(host, "guard_minutes: 2\nguard_boot_minutes: 1\n")
    host.post_update()
    host.guard()
    rolled = json.loads((host.data / "update-rolled-back").read_text(encoding="utf-8"))
    assert rolled["minutes"] == 2 and (rolled["version"], rolled["prev"]) == (host.new, host.prev), rolled


def test_without_the_setting_the_mark_carries_the_default_window(tmp_path):
    host = _Host(tmp_path)
    _conf(host, None)
    host.post_update()
    host.guard()
    assert json.loads((host.data / "update-rolled-back").read_text(encoding="utf-8"))["minutes"] == 10


# ── дата снимка ──────────────────────────────────────────────────────────────

def _when(tmp_path: Path, at: int, now: int) -> str:
    script = flat()
    prog = "\n".join(["set -euo pipefail", f"prev_data_now() {{ echo {now}; }}",
                      _extract_func(script, "prev_data_when"), f"prev_data_when {at}"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin", "TZ": "UTC"})
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_the_date_of_the_snapshot_names_the_year_only_when_it_is_not_this_one(tmp_path):
    at = 1794411840                                       # 11.11.2026 15:44 UTC
    assert _when(tmp_path, at, at + 3600) == "11.11 15:44"
    assert _when(tmp_path, at, at + 60 * 86400) == "11.11.26 15:44", "год сменился — год называется"


# ── служба хоста без своего кода ─────────────────────────────────────────────

@pytest.mark.parametrize("filled", [False, True], ids=["empty", "filled"])
def test_the_core_start_without_core_in_the_code_takes_away_an_empty_state_dir(tmp_path, filled):
    from tests.unit.test_core_unit_script import _exec_start
    state = tmp_path / "state"; state.mkdir()
    if filled:
        (state / "desired").mkdir()
    r, _seen = _exec_start(tmp_path, flat(), mark=False)
    assert r.returncode == 78, r.stderr
    assert state.exists() is filled, "каталог состояния: пустой — прочь, с содержимым — не трогать"


def test_the_core_start_with_core_in_the_code_keeps_the_state_dir(tmp_path):
    from tests.unit.test_core_unit_script import _exec_start
    state = tmp_path / "state"; state.mkdir()
    r, _seen = _exec_start(tmp_path, flat(), mark=True)
    assert r.returncode == 0 and state.is_dir(), r.stderr


# ── окружение новой версии после отката из ExecStartPre ──────────────────────

def test_the_environment_left_by_a_rollback_at_start_goes_with_the_next_prune(tmp_path):
    """Откат из ExecStartPre окружение новой версии не трогает (его держит идущий
    запуск); следующая уборка окружений — фиксация или откат следующего обновления,
    `awg-bot rollback`, `reconfigure` — оставляет только то, на что смотрит ссылка."""
    host = _Host(tmp_path)
    host.post_update()
    _age(host, 40)
    host.guard("--start", run_rc=1)                      # таймер не взвести — откат прямо на старте
    assert host.whose() == "old" and host.venv() == host.env_old
    assert host.env_new.is_dir(), "откат из ExecStartPre убрал окружение под идущим запуском"
    script = flat()
    prog = "\n".join(["set -euo pipefail", f'INSTALL_DIR="{host.inst}"; UPDATE_GUARD="{host.data}/update-guard"',
                      "hold_get() { echo; }; prev_data_get() { echo; }",
                      _extract_func(script, "venv_prune"), "venv_prune"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert not host.env_new.exists() and host.env_old.is_dir()
