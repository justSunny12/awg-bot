"""Сторож пола схемы: DDL свежей базы — ровно тот, что записан в полу.

Пол — `tests5/arch/schema_floor.sql`: схема свежей базы, созданной текущим кодом так, как
её создаёт первый старт службы (`kernel.schema.create(con, schema.collect(roles.defs(роль)))`),
в нормальном виде — каждое `sql` из `sqlite_master` (таблицы, индексы, триггеры,
представления) одной строкой, без комментариев, пробелы свёрнуты, строки по порядку. Пол
— на каждую роль, если схемы ролей расходятся (`ROLES`).

Правило: правка DDL идёт только вместе с шагом схемы (`kernel.migrate.STEPS`), который
приводит к ней базы живых установок, и с обновлением пола в том же коммите —
`python -m tests5.arch.test_schema_floor` переснимает его с текущего кода.

Цена ошибки: таблица или колонка, добавленная в DDL без шага схемы, есть только в
свежих базах; на обновлённых хостах первый же запрос к ней падает «no such column», и
узнают об этом люди, а не прогон.

Пол видит только то, что делает создание схемы. Поэтому второй сторож — по литералам:
`CREATE TABLE|INDEX|TRIGGER|VIEW`, `ALTER TABLE`, `DROP …` в строках кода `awgbot/`.
Таблицы описывает их владелец: DDL законен в описании таблиц модуля агента
(`awgbot/agent/**/store/schema.py`) и в схеме ядра (`awgbot/agent/kernel/schema.py`) —
это правило. Своя база бота (`ui.db`) — не база агента и под пол не идёт: её таблицы описаны в
одном месте, `awgbot/bot/store/schema.py`, — тоже по правилу. Вне правила — только места перечня `DDL_FILES` (каждое с причиной), и
каждому — только его виды операторов. DDL в новом месте — схема, которую пол не
увидит: провал.
"""
from __future__ import annotations

import ast
import re
import sqlite3
import sys
from pathlib import Path

import pytest

from awgbot.agent import roles
from awgbot.agent.kernel import schema
from tests5.kit.arch import ROOT, data_lines, parsed

HERE = Path(__file__).resolve().parent
# Роли, чьи модули объявлены в `roles.defs`, и пол каждой.
ROLES: dict[str, str] = {"gateway": "schema_floor_gateway.sql", "server": "schema_floor_server.sql"}
HEADER = (
    "-- Пол схемы роли {role}: DDL свежей базы текущего кода, по строке на объект (tests5/arch/test_schema_floor.py).\n"
    "-- Правка DDL — только с шагом схемы и с обновлением этого файла в том же коммите:\n"
    "-- python -m tests5.arch.test_schema_floor\n"
)


def normalize(sql: str) -> str:
    """Одна строка: без `--`-комментариев, пробелы свёрнуты, без пробелов у скобок."""
    text = re.sub(r"--[^\n]*", "", sql)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\(\s+", "(", text)
    text = re.sub(r"\s+\)", ")", text)
    text = re.sub(r"\s+,", ",", text)
    return text.rstrip(";") + ";"


def current(tmp: Path, role: str) -> list[str]:
    """Нормальный вид схемы свежей базы роли, созданной текущим кодом."""
    con = sqlite3.connect(str(tmp / f"floor-{role}.db"))
    try:
        schema.create(con, schema.collect(roles.defs(role)))      # type: ignore[arg-type]
        rows = con.execute(
            "SELECT sql FROM sqlite_master WHERE type IN ('table', 'index', 'trigger', 'view') "
            "AND name NOT LIKE 'sqlite_%' AND sql IS NOT NULL").fetchall()
    finally:
        con.close()
    return sorted(normalize(r[0]) for r in rows)


def read_floor(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("--")]


def difference(floor: list[str], now: list[str]) -> str:
    gone = [f"  - {s}" for s in floor if s not in set(now)]
    new = [f"  + {s}" for s in now if s not in set(floor)]
    return "\n".join(gone + new)


@pytest.mark.parametrize("role", sorted(ROLES))
def test_the_schema_of_a_fresh_database_equals_the_floor(tmp_path, role):
    floor = read_floor((HERE / ROLES[role]).read_text(encoding="utf-8"))
    assert floor, "пол схемы пуст — пересними: python -m tests5.arch.test_schema_floor"
    now = current(tmp_path, role)
    assert now == floor, (
        f"DDL базы роли {role} разошёлся с полом схемы. Правка DDL идёт только вместе с шагом схемы "
        "(живые базы должны прийти к той же схеме) и с обновлением пола в том же коммите: "
        "python -m tests5.arch.test_schema_floor\n" + difference(floor, now))


@pytest.mark.parametrize("role", sorted(ROLES))
def test_the_floor_is_sorted_and_has_one_statement_per_line(role):
    floor = read_floor((HERE / ROLES[role]).read_text(encoding="utf-8"))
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


@pytest.mark.parametrize("role", sorted(ROLES))
def test_the_floor_sees_tables_and_indexes(tmp_path, role):
    """Пол не только про таблицы: индексы — тоже часть схемы; сторож не зелёный по пустоте."""
    now = current(tmp_path, role)
    assert sum(s.startswith("CREATE TABLE ") for s in now) >= 10, f"в схеме роли {role} меньше 10 таблиц"
    assert any(s.startswith(("CREATE INDEX ", "CREATE UNIQUE INDEX ")) for s in now), (
        f"в схеме роли {role} нет индексов")


# ── DDL в литералах ─────────────────────────────────────────────────────────

_DDL = re.compile(r"\b(CREATE\s+(?:TEMP(?:ORARY)?\s+)?(?:UNIQUE\s+)?(?:VIRTUAL\s+)?(?:TABLE|INDEX|TRIGGER|VIEW)"
                  r"|ALTER\s+TABLE|DROP\s+(?:TABLE|INDEX|TRIGGER|VIEW))\b", re.I)

# Где живёт DDL по правилу: описание таблиц модуля агента и схема ядра.
SCHEMA_KERNEL = "awgbot/agent/kernel/schema.py"
SCHEMA_BOT = "awgbot/bot/store/schema.py"


def schema_home(path: str) -> bool:
    """Файл, где DDL законен по правилу: `<модуль агента>/store/schema.py`, схема ядра или схема базы бота."""
    return path in (SCHEMA_KERNEL, SCHEMA_BOT) or (path.startswith("awgbot/agent/") and path.endswith("/store/schema.py"))


# Места вне правила и какие операторы там стоят. Новое место — только вместе с шагом схемы и
# строкой здесь. Перечень — `schema_floor_ddl.txt`, строки «файл: ОПЕРАТОР — причина».
def _ddl_files(path: Path) -> dict[str, tuple[frozenset[str], str]]:
    out: dict[str, set[str]] = {}
    why: dict[str, str] = {}
    for ln in data_lines(path):
        f, _, rest = ln.partition(": ")
        stmt, _, reason = rest.partition(" — ")
        out.setdefault(f, set()).add(stmt)
        why[f] = min(why.get(f, reason), reason, key=len)
    return {f: (frozenset(kinds), why[f]) for f, kinds in out.items()}


DDL_FILES: dict[str, tuple[frozenset[str], str]] = _ddl_files(HERE / "schema_floor_ddl.txt")


def ddl_literals(src: str) -> list[tuple[int, str]]:
    """(строка, оператор) каждого DDL в строковых литералах файла; докстринги — не код."""
    tree = parsed(src)
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            out.extend((node.lineno, re.sub(r"\s+", " ", m.group(1)).upper()) for m in _DDL.finditer(node.value))
    return sorted(out)


def ddl_outside(files: dict[str, str], allowed_files: dict[str, tuple[frozenset[str], str]] = DDL_FILES) -> list[str]:
    """DDL не там или не того вида: {путь: исходник} → нарушения."""
    out = []
    for path, src in sorted(files.items()):
        if schema_home(path):
            continue
        allowed = allowed_files.get(path, (frozenset(), ""))[0]
        out.extend(f"{path}:{line}: {stmt}" for line, stmt in ddl_literals(src) if stmt not in allowed)
    return out


def _product() -> dict[str, str]:
    return {p.relative_to(ROOT).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted((ROOT / "awgbot").rglob("*.py")) if "__pycache__" not in p.parts}


def test_ddl_literals_live_only_in_the_schema_modules():
    product = _product()
    assert len(product) >= 500, f"обход видит {len(product)} файлов — сторож смотрит не туда"
    bad = ddl_outside(product)
    assert not bad, ("DDL вне модулей схемы — пол схемы его не видит. Правка схемы идёт только "
                     "шагом схемы и с обновлением пола в том же коммите "
                     "(место вне описаний таблиц — строкой в DDL_FILES с причиной):\n" + "\n".join(bad))


def test_every_allowed_ddl_file_still_holds_its_ddl():
    """Перечень не копит мёртвых разрешений: файл без DDL уходит из него, вид без оператора — тоже."""
    product = _product()
    stale = [p for p in DDL_FILES if p not in product or not ddl_literals(product[p])]
    assert not stale, f"в этих файлах DDL больше нет — убери их из DDL_FILES: {stale}"
    spare = [f"{p}: {k}" for p, (kinds, _why) in sorted(DDL_FILES.items()) if p in product
             for k in sorted(kinds - {s for _l, s in ddl_literals(product[p])})]
    assert not spare, f"вид оператора в DDL_FILES, которого в файле нет — сними: {spare}"
    assert all(len(why) >= 10 for _kinds, why in DDL_FILES.values()), "у строки перечня нет причины"
    ruled = sorted(p for p in DDL_FILES if schema_home(p))
    assert not ruled, f"DDL этих файлов законен по правилу — строка перечня лишняя: {ruled}"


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
    trig = "awgbot/agent/zz/triggers.py"
    allowed = {trig: (frozenset({"CREATE TEMP TRIGGER", "DROP TRIGGER"}), "образец разрешения")}
    assert ddl_outside({trig: src}, allowed) == [
        f"{trig}:4: CREATE TABLE", f"{trig}:5: ALTER TABLE",
        f"{trig}:6: DROP VIEW"], "в разрешённом файле — только его виды операторов"


def test_ddl_lives_in_the_owner_schema_by_rule_and_is_caught_elsewhere():
    """Сторож сторожа: DDL в описании таблиц модуля (`store/schema.py`), в схеме ядра и в схеме базы
    бота — по правилу, без строки перечня; в хранилище модуля, в его операциях, в `schema.py` вне
    `store/` и в прочих файлах хранилища бота — провал."""
    src = "def f(cur):\n    cur.execute('CREATE TABLE IF NOT EXISTS t (a INTEGER)')\n"
    for home in ("awgbot/agent/zz/store/schema.py", "awgbot/agent/zz/yy/store/schema.py", SCHEMA_KERNEL, SCHEMA_BOT):
        assert ddl_outside({home: src}, {}) == [], home
    for stray in ("awgbot/agent/zz/store/__init__.py", "awgbot/agent/zz/ops.py", "awgbot/agent/zz/schema.py",
                  "awgbot/core/store/schema.py", "awgbot/bot/store/nav.py", "awgbot/bot/schema.py",
                  "awgbot/bot/store/zz/schema.py"):
        assert ddl_outside({stray: src}, {}) == [f"{stray}:2: CREATE TABLE"], stray


if __name__ == "__main__":
    import tempfile
    sys.path.insert(0, str(ROOT))
    with tempfile.TemporaryDirectory() as d:
        for one, name in ROLES.items():
            (HERE / name).write_text(HEADER.format(role=one) + "".join(s + "\n" for s in current(Path(d), one)),
                                     encoding="utf-8")
    print("пол схемы переснят: " + ", ".join(sorted(ROLES.values())))
