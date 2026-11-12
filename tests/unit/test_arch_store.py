"""Сторож хранилищ модулей агента (`awgbot/agent/**/store.py`, пакет `store/`).

Хранилище модуля — класс `Store`, который берёт ядро конструктором и пишет SQL
только по своим таблицам: пишет — владелец таблицы по реестру владения,
читает — владелец или названный в `reads`. Запрос к чужой таблице в обход её
владельца — второй писатель у ресурса: правила владельца (что считать
изменением, что едет в реплику) на него не действуют.

Растяжка против невнимательности: таблицы ищутся в строковых литералах файла
по словам SQL; запрос, собранный из частей без этих слов, сторож не увидит.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from awgbot.agent.kernel import storebase, tables
from awgbot.agent.kernel.db import Kernel
from awgbot.proto import owners
from tests.archkit import PKG, ROOT, inherit_problems, module_name

pytestmark = pytest.mark.unit

_NAME = r"([A-Za-z_][A-Za-z0-9_]*)\b"
_WRITE = re.compile(
    r"\b(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|REPLACE\s+INTO|UPDATE(?:\s+OR\s+\w+)?|DELETE\s+FROM"
    r"|CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE(?:\s+IF\s+NOT\s+EXISTS)?|ALTER\s+TABLE|DROP\s+TABLE(?:\s+IF\s+EXISTS)?)"
    r"\s+(?!SET\b)" + _NAME, re.IGNORECASE)
# имя со скобкой вплотную — табличная функция (`json_each(…)`), а не таблица
_READ = re.compile(r"\b(?:FROM|JOIN)\s+" + _NAME + r"(?!\()", re.IGNORECASE)
_CTE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s+AS\s*(?:NOT\s+MATERIALIZED\s*|MATERIALIZED\s*)?\(", re.IGNORECASE)
_SQL = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE|REPLACE|CREATE|ALTER|DROP)\b")


def store_files(pkg: Path = PKG) -> list[Path]:
    """Файлы хранилищ модулей агента: `store.py` и всё в пакете `store/`; ядро — не модуль."""
    agent = pkg / "agent"
    out = []
    for path in sorted(agent.rglob("*.py")):
        bits = path.relative_to(agent).with_suffix("").parts
        if "__pycache__" in bits or bits[0] == "kernel" or len(bits) < 2:
            continue
        if "store" in bits[1:]:
            out.append(path)
    return out


def owner_module(path: Path, root: Path = ROOT) -> str:
    """Модуль-хозяин хранилища именем реестра: `awgbot/agent/reserve/pair/store.py` → `agent.reserve.pair`."""
    bits = module_name(path, root).split(".")[1:]
    return ".".join(bits[:bits.index("store", 2)])


def _literals(src: str) -> list[tuple[int, str]]:
    """Строковые литералы файла, кроме описаний; f-строка — её текст с «?» на месте подстановок."""
    tree = ast.parse(src)
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docs.add(id(first.value))
    inner = {id(v) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for v in n.values}
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            text = "".join(v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else "?"
                           for v in node.values)
            out.append((node.lineno, text))
        elif (isinstance(node, ast.Constant) and isinstance(node.value, str)
              and id(node) not in docs and id(node) not in inner):
            out.append((node.lineno, node.value))
    return out


def sql_problems(module: str, src: str, reg: owners.Registry) -> list[str]:
    """«строка: что» по каждой таблице в SQL файла хранилища модуля `module`,
    которую модуль не вправе трогать."""
    out: list[str] = []
    for line, text in _literals(src):
        if _SQL.search(text.upper()) is None:
            continue
        local = {m.group(1).lower() for m in _CTE.finditer(text)}
        written = {m.group(1) for m in _WRITE.finditer(text)}
        read = {m.group(1) for m in _READ.finditer(text)} - written
        for table in sorted(written):
            rec = reg.find("db", table)
            if rec is None:
                out.append(f"{line}: {table} — таблицы нет в реестре владения")
            elif not (module == rec.owner or module.startswith(rec.owner + ".")):
                out.append(f"{line}: {table} — пишет только владелец {rec.owner}")
        for table in sorted(read):
            if table.lower() in local:
                continue
            if reg.find("db", table) is None:
                out.append(f"{line}: {table} — таблицы нет в реестре владения")
            elif not reg.may_touch(module, "db", table):
                out.append(f"{line}: {table} — чужая таблица: читай через api владельца или запишись в reads")
    return out


def shape_problems(src: str) -> list[str]:
    """Форма хранилища: класс `Store` без предков, конструктор берёт ядро."""
    tree = ast.parse(src)
    stores = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Store"]
    if not stores:
        return ["нет класса Store"]
    out = []
    for cls in stores:
        if cls.bases or cls.keywords:
            out.append("class Store: наследование — основание берётся композицией")
        init = next((n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "__init__"), None)
        if init is None or [a.arg for a in init.args.args[:2]] != ["self", "kernel"]:
            out.append("class Store: конструктор — __init__(self, kernel, …)")
    return out


def _problems(files: list[Path], reg: owners.Registry, root: Path = ROOT) -> list[str]:
    out = []
    for path in files:
        src = path.read_text(encoding="utf-8")
        rel = path.relative_to(root).as_posix()
        out += [f"{rel}:{p}" for p in sql_problems(owner_module(path, root), src, reg)]
        if path.name == "store.py":
            out += [f"{rel}: {p}" for p in shape_problems(src)]
    return out


# ── сторож ───────────────────────────────────────────────────────────────────

# Тела, перенесённые в каталоги хранилищ текстом как есть, которые хранилищами по форме ещё не стали:
# операторы журнала пары применяют, откатывают и переносят события строк любой таблицы (имя таблицы
# подстановкой, схема `main.` перед ним, номера событий в `sqlite_sequence`), а слой базы журнала и
# хранилище пары — прежние примеси `Database` над его соединением. Файл → зачем. Перечень закрыт в обе
# стороны: файл, у которого находок больше нет, снимается; новый файл сюда не вписывается.
CARRIED: dict[str, str] = {
    "awgbot/agent/reserve/journal/store/apply.py": "применение событий держателя к строкам любой таблицы",
    "awgbot/agent/reserve/journal/store/counts.py": "пачки счётчиков: трафик устройств и архив месяца",
    "awgbot/agent/reserve/journal/store/moments.py": "моменты решений по строкам любой таблицы",
    "awgbot/agent/reserve/journal/store/opener.py": "база гостя по журналу: номера событий в sqlite_sequence",
    "awgbot/agent/reserve/journal/store/rebase.py": "перенос хвоста поверх строк любой таблицы",
    "awgbot/agent/reserve/journal/store/triggers.py": "временные триггеры на таблицах из схемы соединения",
    "awgbot/agent/reserve/journal/store/jrn.py": "примесь Database: эпоха и номера событий (sqlite_sequence)",
    "awgbot/agent/reserve/journal/store/jrntail.py": "примесь Database: закрытые ключи устройств хвоста",
    "awgbot/agent/reserve/pair/store.py": "примесь Database: строка пары и администратор второго сервера "
                                          "у идентичности, база прежней схемы — по sqlite_master",
}


def _carried(problem: str) -> bool:
    return problem.split(":", 1)[0] in CARRIED


def test_module_stores_touch_only_tables_the_registry_lets_them():
    assert [p for p in _problems(store_files(), owners.load()) if not _carried(p)] == []


def test_the_carried_list_only_shrinks():
    """Строка перечня, которой прикрывать больше нечего, — готовое разрешение следующему."""
    found = {p.split(":", 1)[0] for p in _problems(store_files(), owners.load())}
    assert sorted(set(CARRIED) - found) == [], "находок в файле больше нет — сними строку перечня"
    assert len(CARRIED) <= 9, "перечень перенесённых тел только сокращается"
    assert all(len(why) >= 10 for why in CARRIED.values())


# ── основание хранилища ──────────────────────────────────────────────────────

def test_the_base_holds_the_kernel_and_gives_its_transaction_and_connection(tmp_path):
    kernel = Kernel(tmp_path / "k.db", busy_timeout_ms=50)
    try:
        base = storebase.Store(kernel)
        with base.tx(immediate=True) as cur:
            tables.ensure_services(base.conn())
            assert base.conn() is kernel.conn()
            cur.execute("INSERT INTO action_log (at, actor, op, outcome) VALUES ('x', 'cli:root', 'a.b', 'ok')")
            with base.tx() as inner:                     # вложенная — часть внешней
                inner.execute("INSERT INTO action_log (at, actor, op, outcome) VALUES ('y', 'cli:root', 'a.b', 'ok')")
        assert kernel.commits == 1
        assert base.conn().execute("SELECT COUNT(*) FROM action_log").fetchone()[0] == 2
    finally:
        kernel.close()


def test_the_base_has_no_logic_of_its_own():
    path = Path(storebase.__file__)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef))
    assert cls.name == "Store" and not cls.bases and inherit_problems(path) == []
    methods = {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}
    assert set(methods) == {"__init__", "tx", "conn"}
    for name in ("tx", "conn"):
        body = [n for n in methods[name].body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
        assert len(body) == 1 and isinstance(body[0], ast.Return), f"{name}: только передача ядру"
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                and _SQL.search(n.value) and "SELECT …" not in n.value], "в основании нет запросов"


# ── сторож видит своё и чужое (подставной пример) ────────────────────────────

REGISTRY = owners.parse('''
[db.things]
owner = "agent.zzthings"
jrn = "решение"
backup = "in"
replica = { pkg = "in", merge = "cur" }

[db.thing_notes]
owner = "agent.zzthings"
jrn = "местное"
backup = "in"
replica = { pkg = "out", merge = "cur" }

[db.clients]
owner = "agent.users"
reads = ["agent.zzthings"]
jrn = "решение"
backup = "in"
replica = { pkg = "in", merge = "cur" }

[db.devices]
owner = "agent.devices"
jrn = "решение"
backup = "in"
replica = { pkg = "in", merge = "cur" }
''')

OWN = '''
"""Хранилище вещей: SELECT * FROM devices в описании — не запрос."""
from awgbot.agent.kernel import storebase


class Store:
    def __init__(self, kernel):
        self._db = storebase.Store(kernel)

    def add(self, name):
        with self._db.tx() as cur:
            cur.execute("INSERT INTO things (name) VALUES (?)", (name,))
            cur.execute("INSERT OR REPLACE INTO thing_notes (thing, note) VALUES (?, '') "
                        "ON CONFLICT(thing) DO UPDATE SET note = excluded.note", (cur.lastrowid,))

    def of_client(self, client):
        return self._db.conn().execute(
            "WITH mine AS (SELECT id FROM things WHERE owner = ?) "
            "SELECT t.id, c.name FROM mine JOIN things t ON t.id = mine.id "
            "JOIN clients c ON c.id = t.owner, json_each(t.tags)", (client,)).fetchall()

    def drop(self, table_suffix, id):
        self._db.conn().execute(f"DELETE FROM things WHERE {table_suffix} = ?", (id,))
        self._db.conn().execute("UPDATE things SET name = '' WHERE id = ?", (id,))
'''


def test_own_sql_passes():
    assert sql_problems("agent.zzthings", OWN, REGISTRY) == []
    assert shape_problems(OWN) == []


def test_a_submodule_store_touches_the_tables_of_its_module():
    assert sql_problems("agent.zzthings.notes", OWN, REGISTRY) == []


@pytest.mark.parametrize("sql, what", [
    ("SELECT id FROM devices WHERE client_id = ?", "devices — чужая таблица"),
    ("SELECT t.id FROM things t JOIN devices d ON d.id = t.device", "devices — чужая таблица"),
    ("UPDATE clients SET name = ? WHERE id = ?", "clients — пишет только владелец agent.users"),
    ("INSERT INTO clients (name) VALUES (?)", "clients — пишет только владелец"),
    ("insert or ignore into clients (name) values (?)", "clients — пишет только владелец"),
    ("DELETE FROM devices WHERE id = ?", "devices — пишет только владелец agent.devices"),
    ("REPLACE INTO devices (id) VALUES (?)", "devices — пишет только владелец"),
    ("ALTER TABLE things ADD COLUMN x TEXT; DROP TABLE IF EXISTS devices", "devices — пишет только владелец"),
    ("SELECT name FROM sqlite_master WHERE type = 'table'", "sqlite_master — таблицы нет в реестре"),
    ("CREATE TABLE IF NOT EXISTS scratch (id INTEGER)", "scratch — таблицы нет в реестре"),
    ("SELECT * FROM (SELECT id FROM devices)", "devices — чужая таблица"),
])
def test_a_foreign_table_fails(sql, what):
    src = f"class Store:\n    def __init__(self, kernel):\n        self.q = {sql!r}\n"
    found = sql_problems("agent.zzthings", src, REGISTRY)
    assert len(found) == 1 and what in found[0], found


def test_a_foreign_table_fails_in_an_f_string_and_in_a_split_literal():
    src = ('class Store:\n    def __init__(self, kernel):\n'
           '        self.a = f"SELECT {cols} FROM devices WHERE id = ?"\n'
           '        self.b = ("SELECT id "\n                  "FROM devices")\n')
    assert [p.split(": ", 1)[1].split(" — ")[0] for p in sql_problems("agent.zzthings", src, REGISTRY)] == [
        "devices", "devices"]


def test_reading_is_open_to_the_named_reader_and_writing_is_not():
    read = "class Store:\n    def __init__(self, kernel):\n        self.q = 'SELECT name FROM clients'\n"
    assert sql_problems("agent.zzthings", read, REGISTRY) == []
    assert len(sql_problems("agent.devices", read, REGISTRY)) == 1


@pytest.mark.parametrize("src, what", [
    ("def get(con):\n    return 1\n", "нет класса Store"),
    ("class Store(Base):\n    def __init__(self, kernel):\n        pass\n", "наследование"),
    ("class Store:\n    def __init__(self, db):\n        pass\n", "конструктор"),
    ("class Store:\n    pass\n", "конструктор"),
])
def test_a_store_out_of_shape_fails(src, what):
    assert any(what in p for p in shape_problems(src))


def test_the_scan_finds_stores_of_modules_and_spares_the_kernel(tmp_path):
    agent = tmp_path / "awgbot" / "agent"
    for rel, body in {
        "zzthings/store.py": OWN,
        "zzthings/api.py": "Q = 'SELECT * FROM devices'\n",                    # не хранилище — другой сторож
        "zzthings/notes/store/__init__.py": "",
        "zzthings/notes/store/rows.py": "Q = 'DELETE FROM devices'\n",
        "kernel/store.py": "Q = 'SELECT * FROM devices'\n",
        "store.py": "Q = 'SELECT * FROM devices'\n",
    }.items():
        path = agent / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    files = store_files(tmp_path / "awgbot")
    assert [p.relative_to(agent).as_posix() for p in files] == [
        "zzthings/notes/store/__init__.py", "zzthings/notes/store/rows.py", "zzthings/store.py"]
    assert [owner_module(p, tmp_path) for p in files] == ["agent.zzthings.notes"] * 2 + ["agent.zzthings"]
    found = _problems(files, REGISTRY, tmp_path)
    assert found == ["awgbot/agent/zzthings/notes/store/rows.py:1: devices — пишет только владелец agent.devices"]
