"""Линия схемы внутри 5.x: шаги идут подряд, свежая схема равна базовой со всеми шагами.

Схема `BASE` (5.0.0) создаётся целиком `schema.create`; каждый следующий выпуск 5.x, меняющий
схему, приносит шаг `migrate.Step` с номером `BASE + 1`, `BASE + 2`, … — файлом
`agent/kernel/steps/sNNN.py`. Правила:

- номера подряд с `BASE + 1`, без пропусков и повторов; номер файла — номер его шага, и
  шаг объявлен в своём файле: номер, однажды выпущенный, не достаётся другому шагу;
- выпуск шага (`since`) — версия этой линии, и шаги идут по выпускам не назад;
- база, созданная схемой `BASE` и прошедшая все шаги, равна свежей базе текущего кода.

Схема `BASE` — пол схемы (`tests5/arch/schema_floor_*.sql`) на теге первого выпуска линии
(`git show v<COMPAT_FLOOR>:…`): пол движется с каждым шагом, а на теге он — схема `BASE`.
Пока шагов нет, свежая схема и есть `BASE`. Нет git или тега — сверка с ней пропускается.

Цена ошибки: свежая установка и обновлённая получают разные базы; первый запрос к колонке,
которой нет у одной из них, падает у людей, а не в прогоне.
"""
from __future__ import annotations

import shutil
import sqlite3
import subprocess
from pathlib import Path
from typing import Sequence

import pytest

from awgbot.agent.kernel import migrate
from awgbot.agent.kernel.db import Kernel
from awgbot.common.compat import COMPAT_FLOOR, version_key
from tests5.arch.test_schema_floor import ROLES, current, normalize, read_floor
from tests5.kit.arch import ROOT

pytestmark = pytest.mark.unit

STEPS_DIR = ROOT / "awgbot" / "agent" / "kernel" / "steps"
STEPS_PKG = "awgbot.agent.kernel.steps"


def numbering_problems(steps: Sequence[migrate.Step], base: int = migrate.BASE) -> list[str]:
    """Номера, выпуски и заголовки шагов против правил линии."""
    out = []
    numbers = [s.number for s in steps]
    if numbers != list(range(base + 1, base + 1 + len(steps))):
        out.append(f"номера шагов {numbers} — не подряд с {base + 1}")
    floor = version_key(COMPAT_FLOOR)
    prev: tuple[int, ...] = ()
    for s in steps:
        since = version_key(s.since)
        if since is None or since[:1] != floor[:1] or since[:3] < floor[:3]:
            out.append(f"шаг {s.number}: выпуск {s.since!r} — не версия линии {COMPAT_FLOOR}")
        elif since < prev:
            out.append(f"шаг {s.number}: выпуск {s.since} раньше выпуска предыдущего шага")
        else:
            prev = since
        if not s.title.strip():
            out.append(f"шаг {s.number}: без заголовка")
    return out


def files_problems(files: Sequence[str], steps: Sequence[tuple[int, str]], pkg: str = STEPS_PKG) -> list[str]:
    """Файлы `sNNN.py` каталога шагов против пар (номер шага, модуль его функции)."""
    out = []
    want = {f"s{n:03d}.py" for n, _ in steps}
    out += [f"файл {f}: шага с таким номером нет" for f in sorted(set(files) - want)]
    out += [f"шаг {f[1:4].lstrip('0')}: нет файла {f}" for f in sorted(want - set(files))]
    out += [f"шаг {n}: объявлен в {mod}, а не в {pkg}.s{n:03d}" for n, mod in steps if mod != f"{pkg}.s{n:03d}"]
    return out


_ORDER = ("CREATE TABLE ", "CREATE VIEW ")


def _kind(statement: str) -> int:
    """Порядок создания: таблицы, представления, затем индексы и триггеры, которые на них ссылаются."""
    return next((k for k, p in enumerate(_ORDER) if statement.startswith(p)), len(_ORDER))


def replay(base: Sequence[str], steps: Sequence[migrate.Step], tmp: Path) -> list[str]:
    """Нормальный вид схемы базы, созданной операторами `base` с номером `BASE` и
    доведённой шагами `steps` настоящим `migrate.run`."""
    path = tmp / "line.db"
    con = sqlite3.connect(str(path))
    try:
        con.executescript("\n".join(sorted(base, key=_kind)))
        con.execute(f"PRAGMA user_version = {int(migrate.BASE)}")
        con.commit()
    finally:
        con.close()
    kernel = Kernel(path)
    try:
        migrate.run(kernel, steps)
        rows = kernel.conn().execute(
            "SELECT sql FROM sqlite_master WHERE type IN ('table', 'index', 'trigger', 'view') "
            "AND name NOT LIKE 'sqlite_%' AND sql IS NOT NULL").fetchall()
    finally:
        kernel.close()
    return sorted(normalize(r[0]) for r in rows)


def line_base(role: str) -> list[str] | None:
    """Схема `BASE` роли — пол схемы на теге первого выпуска линии; `None` — нет git или тега."""
    if not shutil.which("git"):
        return None
    got = subprocess.run(["git", "-C", str(ROOT), "show", f"v{COMPAT_FLOOR}:tests5/arch/{ROLES[role]}"],
                         capture_output=True, text=True, timeout=30)
    return read_floor(got.stdout) if got.returncode == 0 else None


# ── настоящее дерево ─────────────────────────────────────────────────────────

def test_the_steps_are_numbered_in_a_row_within_the_line():
    assert numbering_problems(migrate.STEPS) == []
    assert migrate.latest() == migrate.BASE + len(migrate.STEPS)


def test_every_step_lives_in_the_file_of_its_number():
    files = [p.name for p in STEPS_DIR.glob("s*.py")]
    assert files_problems(files, [(s.number, s.run.__module__) for s in migrate.STEPS]) == []


@pytest.mark.parametrize("role", sorted(ROLES))
def test_the_base_schema_with_every_step_equals_a_fresh_schema(tmp_path, role):
    fresh = current(tmp_path, role)
    assert sum(s.startswith("CREATE TABLE ") for s in fresh) >= 10, "свежая схема подозрительно мала"
    if migrate.STEPS:
        base = line_base(role)
        if base is None:
            pytest.skip(f"нет git или тега v{COMPAT_FLOOR} — схему BASE не взять")
    else:
        base = fresh                                    # шагов нет: свежая схема и есть BASE
    assert replay(base, migrate.STEPS, tmp_path) == fresh


# ── сторож сторожа: подложенный второй шаг ──────────────────────────────────

_BASE = ["CREATE TABLE clients (id INTEGER PRIMARY KEY);"]
_FRESH = sorted(normalize(s) for s in ("CREATE TABLE clients (id INTEGER PRIMARY KEY, name TEXT)",
                                       "CREATE INDEX clients_name ON clients(name)"))


def _add_name(con: sqlite3.Connection, ctx: migrate.Ctx) -> migrate.Counts:
    con.execute("ALTER TABLE clients ADD COLUMN name TEXT")
    con.execute("CREATE INDEX clients_name ON clients(name)")
    return {}


def _forgot_index(con: sqlite3.Connection, ctx: migrate.Ctx) -> migrate.Counts:
    con.execute("ALTER TABLE clients ADD COLUMN name TEXT")
    return {}


def _step(number: int, run: migrate.StepFn = _add_name, since: str = COMPAT_FLOOR, title: str = "имя") -> migrate.Step:
    return migrate.Step(number=number, since=since, title=title, run=run)


def test_a_planted_step_that_brings_the_base_to_the_fresh_schema_passes(tmp_path):
    steps = (_step(migrate.BASE + 1),)
    assert numbering_problems(steps) == []
    assert replay(_BASE, steps, tmp_path) == _FRESH


def test_a_planted_step_that_misses_part_of_the_fresh_schema_is_caught(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert replay(_BASE, (_step(migrate.BASE + 1, _forgot_index),), tmp_path / "a") != _FRESH
    assert replay(_BASE, (), tmp_path / "b") != _FRESH, "без шага база осталась схемой BASE"


def test_planted_gaps_repeats_and_foreign_versions_are_caught():
    b = migrate.BASE
    assert numbering_problems((_step(b + 2),)), "пропуск номера"
    assert numbering_problems((_step(b + 1), _step(b + 1))), "номер дважды"
    assert numbering_problems((_step(b + 1, since="4.2.0"),)), "выпуск ниже линии"
    assert numbering_problems((_step(b + 1, since="6.0.0"),)), "выпуск другой линии"
    assert numbering_problems((_step(b + 1, since="5.0.2"), _step(b + 2, since="5.0.1"))), "выпуски назад"
    assert numbering_problems((_step(b + 1, title=" "),)), "без заголовка"


def test_planted_files_that_do_not_match_their_steps_are_caught():
    pkg = STEPS_PKG
    assert files_problems(["s002.py"], [(2, f"{pkg}.s002")]) == []
    assert files_problems(["s002.py", "s003.py"], [(2, f"{pkg}.s002")]), "файл без шага"
    assert files_problems([], [(2, f"{pkg}.s002")]), "шаг без файла"
    assert files_problems(["s002.py"], [(2, f"{pkg}.s003")]), "шаг объявлен в чужом файле — номер занят другим"
