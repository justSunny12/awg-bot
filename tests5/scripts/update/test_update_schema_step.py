"""awg-bot.sh: номер схемы базы — повод для снимка данных и граница понижения.

Поставка несёт номер схемы базы, к которому приводит её код (`SCHEMA_STEP` в маяке
awgbot/core/compat.py; строки нет — номер не прочитан, отказ), база — свой (`PRAGMA user_version`; файла нет —
0). Вторая половина обновления снимает снимок данных и прикрывает обновление
сторожем с данными не только при переходе через версию совместимости, но и когда
номер нового кода больше номера базы: первый старт переделает базу одним шагом без
пути назад. Номер читается при остановленных службах, только на чтение, Python
окружения; база не читается — обновление отменяется до необратимых шагов, а не идёт
без снимка. `awg-bot update` на поставку с номером меньше, чем у базы, отказывает до
остановки сервиса тем же правилом, что понижение ниже версии совместимости.

Цена ошибки: шаг схемы между сборками одной линии без снимка — откат сторожем ставит
прежний код на переделанную базу, и служба не стартует ни на одной версии; «не
прочитана — значит 0» — то же самое молча; понижение на поставку, которая базы не
прочтёт, — сервис остановлен, а поднять его нечем. Скрипт настоящий целиком (обвязка
сторожа и снимка — tests/unit/test_update_prev_data.py), база — настоящий файл SQLite,
Python окружения — интерпретатор тестов.
"""
from __future__ import annotations

import io
import re
import sqlite3
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from tests5.kit.shell import flat
from tests5.kit.shell import tmp_env
from tests5.scripts.update.test_cli_script import _extract_func
from tests5.scripts.update.test_update_guard import UI_KIND, _tree
from tests5.scripts.update.test_update_prev_data import _Cross

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
OLD, NEW, FLOOR = "5.0.0", "5.0.1", "5.0.0"          # одна линия совместимости: перехода через неё нет
SCHEMA_SAID = ("v{new} переделает базу данных так, что v{old} её больше не прочтёт: сохраняю снимок данных в "
               "{snap} — откат только командой awg-bot rollback, изменения после обновления при откате теряются")


def _db(path: Path, version: int, mark: str = "old") -> None:
    path.unlink(missing_ok=True)
    con = sqlite3.connect(str(path))
    try:
        con.execute("CREATE TABLE t (v TEXT)")
        con.execute("INSERT INTO t VALUES (?)", (f"DUMMY {mark}",))
        con.execute(f"PRAGMA user_version = {int(version)}")
        con.commit()
    finally:
        con.close()


class _Step(_Cross):
    """Установка после первой половины обновления OLD → NEW внутри одной линии: у нового
    кода номер схемы `step` (None — строки в маяке нет), у базы — `db_version`; `db` —
    False (файла базы нет) или "garbage" (файл есть, но не база)."""

    def __init__(self, tmp: Path, *, step: int | None = 1, db_version: int = 0, db: bool | str = True):
        super().__init__(tmp, new=NEW, prev=OLD, floor=FLOOR)
        self.step = step
        (self.inst / "awgbot" / "core" / "compat.py").write_text(
            f'COMPAT_FLOOR = "{FLOOR}"\nUI_KIND = "{UI_KIND}"\n' + (f"SCHEMA_STEP = {step}\n" if step is not None else ""), encoding="utf-8")
        py = self.env_new / "bin" / "python"
        py.unlink(); py.symlink_to(sys.executable)                 # номер схемы отдаёт Python окружения
        for name in ("bot.db", "bot.db-wal", "bot.db-shm"):
            (self.data / name).unlink()
        if db is True:
            _db(self.data / "bot.db", db_version)
        elif db == "garbage":
            (self.data / "bot.db").write_bytes(b"DUMMY not a database " * 8)
        self.before = self.state(self.inst / ".prev-code", self.env_old)

    def live(self) -> None:
        """Новая версия поработала: база переделана на её номер, настройки изменены."""
        _db(self.data / "bot.db", self.step or 0, mark="migrated")
        self.app.write_text('format: 3\n', encoding="utf-8")


# ── снимок по шагу схемы ─────────────────────────────────────────────────────

def test_a_schema_step_inside_the_line_takes_the_snapshot_and_arms_the_guard(tmp_path):
    host = _Step(tmp_path)
    r = host.post_update()
    assert (host.snap / "meta").exists() and host.meta()["PREV"] == OLD
    assert {p.name: p.read_bytes() for p in (host.snap / "db").iterdir()} == host.before["db"]
    assert SCHEMA_SAID.format(new=NEW, old=OLD, snap=host.snap) in r.stderr, r.stderr
    assert "несовместима назад" not in r.stderr, "причина снимка — не та"
    run = [c for c in host.log() if c.startswith("systemd-run")]
    assert len(run) == 1 and run[0].endswith("__update_guard"), host.log()
    assert host.log().index(run[0]) < host.log().index("systemctl start awg-bot")


def test_without_the_mark_the_guard_brings_back_the_base_of_the_old_schema(tmp_path):
    host = _Step(tmp_path)
    host.post_update()
    host.live()
    r = host.guard()
    assert host.state() == host.before, "откат сторожем вернул не всё"
    assert not host.snap.exists() and host.whose() == "old"
    assert f"данные и юниты v{OLD} возвращены из снимка" in r.stdout


def test_reverting_the_set_after_a_schema_step_brings_the_base_back_too(tmp_path):
    host = _Step(tmp_path)
    host.post_update(hold=True)
    host.mark(NEW)
    host.guard("--alive")
    host.live()
    assert (host.inst / ".hold-code" / "whose").read_text(encoding="utf-8") == "old"
    assert host.run("__update_revert").returncode == 0
    assert host.state() == host.before and not host.snap.exists()


def test_a_schema_step_drops_the_hold_of_the_set_and_its_old_snapshot(tmp_path):
    """Ступень набора с шагом схемы: удержание первого прежнего не держится — откат набора
    вернул бы его на базу, переделанную после его снимка; держится версия перед шагом."""
    host = _Step(tmp_path)
    _tree(host.inst / ".hold-code", "4.9.9", FLOOR, "older")
    (host.rootdir / "update-hold").write_text("PREV=4.9.9\nENV=\nAT=0\nRUN=1\n", encoding="utf-8")
    r = host.post_update(hold=True)
    assert "удержание прежней версии v4.9.9 снято" in r.stdout, r.stdout
    assert host.meta()["PREV"] == OLD
    host.mark(NEW)
    host.guard("--alive")
    assert (host.inst / ".hold-code" / "whose").read_text(encoding="utf-8") == "old"


def test_no_schema_step_takes_no_snapshot(tmp_path):
    host = _Step(tmp_path, step=1, db_version=1)                   # тот же номер — шага нет
    r = host.post_update()
    assert not host.snap.exists() and "снимок данных" not in r.stdout + r.stderr, r.stdout + r.stderr
    assert (host.data / "update-guard").exists(), "обычное обновление — сторож без данных, как прежде"


def test_a_step_line_missing_from_the_code_cancels_the_update_before_anything_is_rewritten(tmp_path):
    """Поставка без строки номера: номер не прочитан — не «0»; отмена тем же путём,
    что непрочитанная база."""
    host = _Step(tmp_path, step=None)
    r = host.run("__post_update", "0")
    assert r.returncode == 1, r.stdout + r.stderr
    assert re.search(rf"схема базы {re.escape(str(host.data))}/bot\.db не прочитана \(номер схемы базы поставки не "
                     r"прочитан: .+/awgbot/core/compat\.py\) — не узнать, нужен ли снимок данных: обновление "
                     r"отменено, возвращаю прежнюю версию", r.stderr), r.stderr
    assert not host.snap.exists() and "install_unit" not in host.log(), "шаги новой версии начались без снимка"
    assert host.state() == host.before


def test_an_unreadable_base_cancels_the_update_before_anything_is_rewritten(tmp_path):
    host = _Step(tmp_path, db="garbage")
    r = host.run("__post_update", "0")
    assert r.returncode == 1, r.stdout + r.stderr
    assert re.search(rf"схема базы {re.escape(str(host.data))}/bot\.db не прочитана \(.+\) — не узнать, нужен ли "
                     r"снимок данных: обновление отменено, возвращаю прежнюю версию", r.stderr), r.stderr
    assert not host.snap.exists() and "install_unit" not in host.log(), "шаги новой версии начались без снимка"
    assert host.state() == host.before
    assert host.log()[-2:] == ["systemctl start awg-agent", "systemctl start awg-bot"] and not (host.data / "update-guard").exists()


def test_a_wipe_does_not_read_the_schema(tmp_path):
    host = _Step(tmp_path, db="garbage")
    r = host.run("__post_update", "1")
    assert r.returncode == 1 and "запусти: sudo awg-bot reconfigure" in r.stderr, r.stdout + r.stderr
    assert "не прочитана" not in r.stderr


# ── понижение на поставку с меньшим номером ──────────────────────────────────

def _archive(path: Path, version: str, step: int | None = None) -> Path:
    files = [("awg-bot/awgbot/__main__.py", b""), ("awg-bot/awg-bot.sh", b"#!/bin/bash\n"),
             ("awg-bot/awgbot/__version__.py", f'__version__ = "{version}"\n'.encode())]
    if step is not None:
        files.append(("awg-bot/awgbot/core/compat.py", f'COMPAT_FLOOR = "{FLOOR}"\nSCHEMA_STEP = {step}\n'.encode()))
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, raw in files:
            ti = tarfile.TarInfo(name); ti.size = len(raw); tar.addfile(ti, io.BytesIO(raw))
    path.write_bytes(buf.getvalue())
    return path


@pytest.mark.parametrize("snapshot", [True, False])
def test_an_archive_that_cannot_read_the_base_points_to_rollback(tmp_path, snapshot):
    """Версия не ниже версии совместимости, но номер схемы у поставки 0, а база —
    уже 1: отказ до остановки сервиса с путём назад, как у понижения ниже линии."""
    host = _Step(tmp_path).sealed()
    if not snapshot:
        assert host.run("rollback", "--forget", typed="forget").returncode == 0
    host.calls.write_text("", encoding="utf-8")
    r = host.run("update", str(_archive(tmp_path / "older.tgz", "5.0.0.1", 0)),
                 env={"AWG_UPDATE_KEEP": "1", "TMPDIR": str(tmp_path)})
    assert r.returncode == 1, r.stdout + r.stderr
    head = r"откат на v5\.0\.0\.1 невозможен, база новее поставки \(схема базы 1, поставка знает 0\): путь назад — awg-bot rollback"
    if snapshot:
        # год — только если не текущий
        assert re.search(head + rf" \(снимок данных v{re.escape(OLD)} от \d\d\.\d\d(?:\.\d\d)? \d\d:\d\d\)", r.stderr), r.stderr
    else:
        assert re.search(head + ", а снимка данных прежней версии здесь нет — остаётся чистая установка", r.stderr), r.stderr
    assert host.whose() == "new" and not [c for c in host.log() if c.startswith("systemctl stop")]


FUNCS = ("locate_tgz", "compat_floor", "tree_version", "version_lt", "schema_step", "schema_step_why",
         "part_owner", "part_run", "db_schema_read", "schema_back_why", "parts_stop", "cmd_update")


def _first_half(tmp_path: Path, *, archive_step: int | None, db: int | str | None) -> tuple[subprocess.CompletedProcess, list[str]]:
    """Настоящая cmd_update до остановки сервиса (как в test_update_floor): подставной
    systemctl на `stop` завершает прогон. `db` — номер схемы базы, "garbage" или None (нет файла)."""
    inst = tmp_path / "opt"; (inst / "awgbot" / "core").mkdir(parents=True)
    (inst / "awgbot" / "core" / "compat.py").write_text(f'COMPAT_FLOOR = "{FLOOR}"\nSCHEMA_STEP = 1\n', encoding="utf-8")
    (inst / "awgbot" / "__version__.py").write_text(f'__version__ = "{NEW}"\n', encoding="utf-8")
    (inst / "venv" / "bin").mkdir(parents=True); (inst / "venv" / "bin" / "python").symlink_to(sys.executable)
    data = tmp_path / "data"; data.mkdir()
    if db == "garbage":
        (data / "bot.db").write_bytes(b"DUMMY not a database " * 8)
    elif db is not None:
        _db(data / "bot.db", int(db))
    tgz = _archive(tmp_path / "awg-bot.tgz", "5.0.2", archive_step)
    log = tmp_path / "calls"
    script = flat()
    prog = "\n".join([
        f'INSTALL_DIR="{inst}"; DATA_DIR="{data}"; SERVICE=awg-bot; AGENT_SERVICE=awg-agent; AWG_UPDATE_KEEP=1; PREV_DATA=""',
        f'SELF_DIR="{tmp_path}"',
        'log() { echo "LOG $*"; }; die() { echo "DIE $*" >&2; exit 1; }; warn() { echo "WARN $*" >&2; }',
        "require_root() { :; }; require_installed() { :; }; ensure_python() { :; }; chown() { :; }",
        # подпись — не предмет этих случаев (test_update_signature.py)
        "update_lock() { :; }; update_mark_clear() { :; }; jobs_probe() { :; }; update_signature_gate() { :; }",
        "prev_return_exec_put() { :; }; prev_return_head_put() { :; }",   # план возврата — до останова: его проверяют другие тесты
        f'systemctl() {{ [[ "$1" == is-active ]] && return 1; echo "systemctl $*" >> "{log}"; [[ "$1" == stop ]] && exit 0; }}',
        *(_extract_func(script, f) for f in FUNCS),
        f'cmd_update "{tgz}"',
    ])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=60, env=tmp_env(tmp_path))
    return r, (log.read_text(encoding="utf-8").splitlines() if log.exists() else [])


@pytest.mark.parametrize("archive_step, db", [(1, 1), (2, 1), (1, None)],
                         ids=["same-step", "newer-step", "no-base"])
def test_an_archive_that_reads_the_base_goes_on(tmp_path, archive_step, db):
    r, calls = _first_half(tmp_path, archive_step=archive_step, db=db)
    assert r.returncode == 0 and calls == ["systemctl stop awg-bot"], r.stdout + r.stderr


@pytest.mark.parametrize("db", [1, None], ids=["base", "no-base"])
def test_a_step_line_missing_from_the_archive_is_refused_not_read_as_zero(tmp_path, db):
    """Строку номера несёт каждая поставка 5.x: её нет — номер не прочитан, и это
    отказ до остановки сервиса тем же путём, что непрочитанная база, а не «0»."""
    r, calls = _first_half(tmp_path, archive_step=None, db=db)
    assert r.returncode == 1, r.stderr
    assert re.search(r"DIE схема базы .+/data/bot\.db не прочитана \(номер схемы базы поставки не прочитан: "
                     r".+/awgbot/core/compat\.py\) — не узнать, прочтёт ли её v5\.0\.2", r.stderr), r.stderr
    assert calls == [], "сервис тронут до отказа"


def test_an_unreadable_base_refuses_before_the_service_stops(tmp_path):
    r, calls = _first_half(tmp_path, archive_step=1, db="garbage")
    assert r.returncode == 1, r.stderr
    assert re.search(rf"DIE схема базы {re.escape(str(tmp_path))}/data/bot\.db не прочитана \(.+\) — не узнать, прочтёт "
                     r"ли её v5\.0\.2: код НЕ подменён, сервис не трогали", r.stderr), r.stderr
    assert calls == [], "сервис тронут до отказа"
    assert list((tmp_path / "tmpdir").iterdir()) == [], "распакованный архив остался во временном каталоге"


# ── чтение номеров ───────────────────────────────────────────────────────────

def _sh(tmp_path: Path, body: str, *, python: bool = True) -> subprocess.CompletedProcess:
    inst = tmp_path / "opt"; inst.mkdir(exist_ok=True)
    if python and not (inst / "venv").exists():
        (inst / "venv" / "bin").mkdir(parents=True); (inst / "venv" / "bin" / "python").symlink_to(sys.executable)
    script = flat()
    prog = "\n".join(["set -euo pipefail", f'INSTALL_DIR="{inst}"; DATA_DIR="{tmp_path}/data"',
                      _extract_func(script, "schema_step"), _extract_func(script, "part_owner"),
                      _extract_func(script, "part_run"), _extract_func(script, "db_schema_read"), body])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=60,
                          env={"PATH": "/usr/bin:/bin"})


def test_the_step_is_read_from_the_real_beacon_and_a_missing_line_is_code_1(tmp_path):
    from awgbot.agent.kernel import migrate
    plain = tmp_path / "plain" / "awgbot" / "core"; plain.mkdir(parents=True)
    (plain / "compat.py").write_text('COMPAT_FLOOR = "5.0.0"\nSCHEMA_STEP = x\n', encoding="utf-8")
    r = _sh(tmp_path, f'schema_step "{ROOT}"; echo; for d in "{tmp_path / "plain"}" "{tmp_path / "nowhere"}"; do '
                      'rc=0; out="$(schema_step "$d")" || rc=$?; echo "rc=$rc out=[$out]"; done')
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.splitlines() == [str(migrate.latest()), "rc=1 out=[]", "rc=1 out=[]"], r.stdout


def test_the_base_number_is_read_read_only(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    r = _sh(tmp_path, 'db_schema_read; echo "n=$DB_SCHEMA"')
    assert r.stdout == "n=0\n", "файла базы нет — номер 0"
    _db(data / "bot.db", 7)
    data.chmod(0o500)                                      # только на чтение: ни -journal, ни -shm рядом не создать
    try:
        was = (data / "bot.db").read_bytes()
        r = _sh(tmp_path, 'db_schema_read; echo "n=$DB_SCHEMA"')
        assert r.returncode == 0 and r.stdout == "n=7\n", r.stdout + r.stderr
        assert (data / "bot.db").read_bytes() == was and sorted(p.name for p in data.iterdir()) == ["bot.db"]
    finally:
        data.chmod(0o700)


def test_an_unreadable_base_gives_a_reason_and_not_a_zero(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    (data / "bot.db").write_bytes(b"DUMMY not a database " * 8)
    r = _sh(tmp_path, 'if db_schema_read; then echo "n=$DB_SCHEMA"; else echo "why=$DB_SCHEMA_WHY"; fi')
    assert r.returncode == 0 and r.stdout.startswith("why=") and r.stdout.strip() != "why=", r.stdout + r.stderr
    assert "n=" not in r.stdout
