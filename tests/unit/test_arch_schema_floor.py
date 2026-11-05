"""Сторож пола схемы: DDL чистой базы — ровно тот, что записан в полу.

Пол — tests/fixtures/arch_schema_floor.sql: схема свежей базы, созданной текущим
кодом (`Database.init_schema()`), в нормальном виде — каждое `sql` из
`sqlite_master` (таблицы, индексы, триггеры, представления) одной строкой, без
комментариев, пробелы свёрнуты, строки по порядку. Схема одна для обеих ролей
(сервер и шлюз) и для гостевого экземпляра: временные триггеры журнала резерва
ставятся на соединение и в `sqlite_master` не попадают.

Правило: правка DDL идёт только вместе с шагом миграции, который приводит к ней
базы живых установок, и с обновлением пола в том же коммите —
`python -m tests.unit.test_arch_schema_floor` переснимает его с текущего кода.

Цена ошибки: таблица или колонка, добавленная в DDL без шага миграции, есть
только в свежих базах; на обновлённых хостах первый же запрос к ней падает
«no such column», и узнают об этом люди, а не прогон. Этим же полом проверяется
переезд схемы на этапе модулей: всё, что переехало, обязано сойтись с ним.

Отличие от tests/unit/test_schema_line.py: тот сторожит, что в линии
совместимости схема только растёт относительно снимка COMPAT_FLOOR; этот —
что любая её правка вообще не прошла молча.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FLOOR = ROOT / "tests" / "fixtures" / "arch_schema_floor.sql"
HEADER = (
    "-- Пол схемы: DDL свежей базы текущего кода, по строке на объект (tests/unit/test_arch_schema_floor.py).\n"
    "-- Правка DDL — только с шагом миграции и с обновлением этого файла в том же коммите:\n"
    "-- python -m tests.unit.test_arch_schema_floor\n"
)

pytestmark = pytest.mark.unit


def normalize(sql: str) -> str:
    """Одна строка: без `--`-комментариев, пробелы свёрнуты, без пробелов у скобок."""
    text = re.sub(r"--[^\n]*", "", sql)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\(\s+", "(", text)
    text = re.sub(r"\s+\)", ")", text)
    text = re.sub(r"\s+,", ",", text)
    return text.rstrip(";") + ";"


def current(tmp: Path) -> list[str]:
    """Нормальный вид схемы чистой базы, созданной текущим кодом."""
    from awgbot.infra.db import Database
    db = Database(str(tmp / "floor.db"))
    try:
        db.init_schema()
        rows = db._connection().execute(
            "SELECT sql FROM sqlite_master WHERE type IN ('table', 'index', 'trigger', 'view') "
            "AND name NOT LIKE 'sqlite_%' AND sql IS NOT NULL").fetchall()
    finally:
        db.close()
    return sorted(normalize(r[0]) for r in rows)


def read_floor(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("--")]


def difference(floor: list[str], now: list[str]) -> str:
    gone = [f"  - {s}" for s in floor if s not in set(now)]
    new = [f"  + {s}" for s in now if s not in set(floor)]
    return "\n".join(gone + new)


def test_the_schema_of_a_fresh_database_equals_the_floor(tmp_path):
    floor = read_floor(FLOOR.read_text(encoding="utf-8"))
    assert floor, "пол схемы пуст — пересними: python -m tests.unit.test_arch_schema_floor"
    now = current(tmp_path)
    assert now == floor, (
        "DDL базы разошёлся с полом схемы. Правка DDL идёт только вместе с шагом миграции "
        "(живые базы должны прийти к той же схеме) и с обновлением пола в том же коммите: "
        "python -m tests.unit.test_arch_schema_floor\n" + difference(floor, now))


def test_the_floor_is_sorted_and_has_one_statement_per_line():
    floor = read_floor(FLOOR.read_text(encoding="utf-8"))
    assert floor == sorted(floor), "строки пола не по порядку — пересними пол, не правь руками"
    assert all(s.startswith("CREATE ") and s.endswith(";") for s in floor), (
        "в полу строка не «CREATE …;» — пересними пол, не правь руками")


def test_normal_form_ignores_layout_and_comments_but_not_definitions():
    """Сторож сторожа: перенос строк, отступы и комментарии — не правка DDL;
    тип колонки, умолчание и новая колонка — правка."""
    a = "CREATE TABLE t (\n    id INTEGER PRIMARY KEY,   -- ключ\n    name TEXT NOT NULL DEFAULT ''\n)"
    assert normalize(a) == normalize("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '')")
    assert normalize(a) == "CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '');"
    for changed in ("CREATE TABLE t (id INTEGER PRIMARY KEY, name BLOB NOT NULL DEFAULT '')",
                    "CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT 'x')",
                    "CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', k INTEGER)"):
        assert normalize(changed) != normalize(a), changed
    diff = difference(["CREATE INDEX a ON t(x);"], ["CREATE INDEX b ON t(x);"])
    assert "- CREATE INDEX a" in diff and "+ CREATE INDEX b" in diff, diff


def test_the_floor_sees_tables_indexes_and_triggers(tmp_path):
    """Пол не только про таблицы: индекс (уникальность двойника) — тоже часть схемы."""
    now = current(tmp_path)
    assert any(s.startswith("CREATE TABLE clients ") for s in now), "в схеме нет таблицы clients"
    assert any(s.startswith("CREATE UNIQUE INDEX idx_devices_twin_uniq ") for s in now), (
        "уникальный индекс двойников ставится init_schema отдельно от DDL — он обязан быть в полу")


@pytest.mark.parametrize("role, guest", [("gateway", False), ("client", True)])
def test_one_floor_serves_both_roles_and_the_guest(tmp_path, monkeypatch, role, guest):
    """Пол один: база шлюза и гостевого экземпляра создаётся той же схемой. Начни
    DDL зависеть от роли — нужен пол на вариант, и этот тест скажет об этом."""
    from awgbot.common import config
    monkeypatch.setattr(config, "ROLE", role)
    monkeypatch.setattr(config, "GUEST", guest)
    assert current(tmp_path) == read_floor(FLOOR.read_text(encoding="utf-8")), (
        f"схема роли {role} (гость: {guest}) отличается от пола — сними пол на каждый вариант")


if __name__ == "__main__":
    import tempfile
    sys.path.insert(0, str(ROOT))
    with tempfile.TemporaryDirectory() as d:
        FLOOR.write_text(HEADER + "".join(s + "\n" for s in current(Path(d))), encoding="utf-8")
    print(f"пол схемы переснят: {FLOOR.relative_to(ROOT)}")
