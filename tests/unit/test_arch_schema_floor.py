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

Пол видит только то, что делает `init_schema()`. Поэтому второй сторож — по
литералам: `CREATE TABLE|INDEX|TRIGGER|VIEW`, `ALTER TABLE`, `DROP …` в
строках кода `awgbot/` разрешены только в перечне `DDL_FILES` ниже, и каждому
файлу — только его виды операторов. DDL в новом месте — схема, которую
пол не увидит: провал.

Отличие от tests/unit/test_schema_line.py: тот сторожит, что в линии
совместимости схема только растёт относительно снимка COMPAT_FLOOR; этот —
что любая её правка вообще не прошла молча.
"""
from __future__ import annotations

import ast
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


# ── DDL в литералах ─────────────────────────────────────────────────────────

_DDL = re.compile(r"\b(CREATE\s+(?:TEMP(?:ORARY)?\s+)?(?:UNIQUE\s+)?(?:VIRTUAL\s+)?(?:TABLE|INDEX|TRIGGER|VIEW)"
                  r"|ALTER\s+TABLE|DROP\s+(?:TABLE|INDEX|TRIGGER|VIEW))\b", re.I)

# Где DDL законен сегодня и какие операторы там стоят. Новое место — только вместе
# с шагом миграции и строкой здесь.
DDL_FILES: dict[str, tuple[frozenset[str], str]] = {
    "awgbot/infra/db/schema/ddl.py": (
        frozenset({"CREATE TABLE", "CREATE INDEX", "CREATE UNIQUE INDEX"}),
        "SCHEMA — DDL свежей базы, его исполняет init_schema; вместе с таблицами ядра он и есть пол"),
    "awgbot/infra/db/schema/mixin.py": (
        frozenset({"CREATE UNIQUE INDEX", "DROP INDEX"}),
        "ensure_twin_unique: уникальный индекс двойников ставится отдельно (база с дублями) — тоже в полу"),
    "awgbot/agent/reserve/journal/store/triggers.py": (
        frozenset({"CREATE TEMP TRIGGER", "DROP TRIGGER"}),
        "временные триггеры журнала резерва на соединение: живут в sqlite_temp_master, не в схеме"),
    "awgbot/agent/kernel/tables.py": (
        frozenset({"CREATE TABLE", "CREATE INDEX", "CREATE UNIQUE INDEX"}),
        "таблицы состояния владельцев, идентичности и служб ядра: одни описания для свежей базы "
        "(init_schema) и для шага перехода (ensure_*)"),
    "awgbot/agent/kernel/steps/s001/state.py": (
        frozenset({"DROP TABLE"}),
        "шаг схемы 1: прежняя общая таблица состояния удаляется после раскладки по таблицам владельцев"),
    "awgbot/agent/kernel/steps/s001/rebuild.py": (
        frozenset({"DROP TABLE", "ALTER TABLE"}),
        "шаг схемы 1: таблица собирается заново по описанию свежей схемы (его операторы приходят из ddl.py "
        "и tables.py, не литералами), прежняя удаляется, новая встаёт на её имя; снятая таблица удаляется"),
    "awgbot/bot/store/_db.py": (
        frozenset({"CREATE TABLE"}),
        "хранилище бота — свой файл рядом с базой (ui.db), не база агента: пол её схемы его не касается"),
}


def ddl_literals(src: str) -> list[tuple[int, str]]:
    """(строка, оператор) каждого DDL в строковых литералах файла; докстринги — не код."""
    tree = ast.parse(src)
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            out.extend((node.lineno, re.sub(r"\s+", " ", m.group(1)).upper()) for m in _DDL.finditer(node.value))
    return sorted(out)


def ddl_outside(files: dict[str, str]) -> list[str]:
    """DDL не там или не того вида: {путь: исходник} → нарушения."""
    out = []
    for path, src in sorted(files.items()):
        allowed = DDL_FILES.get(path, (frozenset(), ""))[0]
        out.extend(f"{path}:{line}: {stmt}" for line, stmt in ddl_literals(src) if stmt not in allowed)
    return out


def _product() -> dict[str, str]:
    return {str(p.relative_to(ROOT)): p.read_text(encoding="utf-8")
            for p in sorted((ROOT / "awgbot").rglob("*.py")) if "__pycache__" not in p.parts}


def test_ddl_literals_live_only_in_the_schema_modules():
    bad = ddl_outside(_product())
    assert not bad, ("DDL вне модулей схемы — пол схемы его не видит. Правка схемы идёт только "
                     "шагом миграции в модуле схемы и с обновлением пола в том же коммите "
                     "(новое законное место — строкой в DDL_FILES с объяснением):\n" + "\n".join(bad))


def test_every_allowed_ddl_file_still_holds_its_ddl():
    """Перечень не копит мёртвых разрешений: файл без DDL уходит из него."""
    product = _product()
    stale = [p for p in DDL_FILES if p not in product or not ddl_literals(product[p])]
    assert not stale, f"в этих файлах DDL больше нет — убери их из DDL_FILES: {stale}"


def test_the_ddl_scan_sees_every_statement_and_spares_docstrings():
    """Сторож сторожа: CREATE/ALTER/DROP в строке, f-строке и строчными буквами
    — ловятся вне перечня и чужого вида в перечне; докстринг — нет."""
    src = ('"""Здесь когда-то был CREATE TABLE clients."""\n'
           "def f(cur, name):\n"
           '    """ALTER TABLE в описании — не код."""\n'
           "    cur.execute('create table if not exists t (a int)')\n"
           "    cur.execute(f'ALTER TABLE {name} ADD COLUMN b TEXT')\n"
           "    cur.execute('DROP VIEW v')\n"
           "    cur.execute('CREATE TEMP TRIGGER x AFTER INSERT ON t BEGIN SELECT 1; END')\n")
    assert [s for _, s in ddl_literals(src)] == ["CREATE TABLE", "ALTER TABLE", "DROP VIEW", "CREATE TEMP TRIGGER"]
    assert len(ddl_outside({"awgbot/agent/devices/store.py": src})) == 4
    trig = "awgbot/agent/reserve/journal/store/triggers.py"
    assert ddl_outside({trig: src}) == [
        f"{trig}:4: CREATE TABLE", f"{trig}:5: ALTER TABLE",
        f"{trig}:6: DROP VIEW"], "в разрешённом файле — только его виды операторов"


if __name__ == "__main__":
    import tempfile
    sys.path.insert(0, str(ROOT))
    with tempfile.TemporaryDirectory() as d:
        FLOOR.write_text(HEADER + "".join(s + "\n" for s in current(Path(d))), encoding="utf-8")
    print(f"пол схемы переснят: {FLOOR.relative_to(ROOT)}")
