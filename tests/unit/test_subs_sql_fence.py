"""Unit: таблицы модулей почты, подписок, трафика и профилей в SQL стоят только
в хранилищах модулей и в названных законных местах.

Таблицу пишет её владелец по реестру владения (`awgbot/proto/owners.toml`):
у него правила, что считать изменением, что пишется в историю и что едет
журналом пары. Запрос к такой таблице из переходника, экрана или такта мимо
модуля — второй писатель, на которого эти правила не действуют (предел
профиля без снимка в истории квоты, отметка без журнала пары).

Законные места: хранилища модулей агента (кто из них какую таблицу вправе
трогать, сверяет сторож хранилищ по тому же реестру), слой базы с прежними
именами, шаги схемы и операторы всей базы — журнал пары, слияние копий, план
восстановления, сверка расхода через резерв.

Что ловится: строковый литерал `.py` (с неявной склейкой и постоянными
частями f-строки), где имя таблицы стоит на месте таблицы — после FROM, JOIN,
INTO, UPDATE, DELETE FROM, ALTER/CREATE/DROP TABLE. Запрос, собранный из
частей без этих слов, и имя таблицы подстановкой (`f"UPDATE {table} …"`)
сторож не видит. Тесты — вне забора. Исключения и зоны закрыты в обе стороны:
исключение или зона, которым больше нечего прикрывать, — красные.
"""
from __future__ import annotations

import ast
import pathlib
import re

import pytest

from awgbot.proto import owners

pytestmark = pytest.mark.unit

REPO = pathlib.Path(__file__).resolve().parents[2]
ROOTS = ("awgbot", "tools")
OWNERS = ("agent.notify.mail", "agent.subscription", "agent.traffic", "agent.users")

_NAME = r"([A-Za-z_][A-Za-z0-9_]*)\b"
_PLACE = re.compile(
    r"\b(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|REPLACE\s+INTO|UPDATE(?:\s+OR\s+\w+)?|DELETE\s+FROM"
    r"|CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE(?:\s+IF\s+NOT\s+EXISTS)?|ALTER\s+TABLE|DROP\s+TABLE(?:\s+IF\s+EXISTS)?"
    r"|FROM|JOIN)\s+(?!SET\b)" + _NAME + r"(?!\()", re.IGNORECASE)

# путь (файл или каталог с «/» на конце) → почему запросы к этим таблицам здесь законны
ZONES = {
    "awgbot/infra/db/": "слой базы: прежние имена, их SQL делегирует хранилищам модулей или ещё не переехал",
    "awgbot/agent/kernel/steps/": "шаги схемы: переносят строки баз прежних выпусков",
    "awgbot/util/rsvjrn/": "журнал пары: применяет и пересчитывает события строк таблиц целиком",
    "awgbot/domain/backup/merge/": "слияние копий: таблицы целиком и правила колонок",
    "awgbot/domain/backup/plan.py": "план восстановления: читает файл копии и текущую базу только на чтение",
    "awgbot/domain/services/reserve/merge_ops.py": "сверка расхода через резерв: читает файлы реплики и снимка",
}

# (файл, таблица) → почему литерал с ней здесь оставлен
EXCEPTIONS: dict[tuple[str, str], str] = {}


def tables(reg: owners.Registry | None = None) -> frozenset[str]:
    """Таблицы базы и таблицы состояния модулей забора — по реестру владения."""
    reg = owners.load() if reg is None else reg
    return frozenset(r.name for r in reg.records if r.kind in ("db", "state") and r.owner in OWNERS)


def _module_store(rel: str) -> bool:
    """Хранилище модуля агента: `store.py` или пакет `store/`; ядро — не модуль."""
    bits = pathlib.PurePosixPath(rel).with_suffix("").parts
    return bits[:2] == ("awgbot", "agent") and len(bits) > 3 and bits[2] != "kernel" and "store" in bits[3:]


def _zone_of(rel: str) -> str | None:
    return next((z for z in ZONES if rel == z or (z.endswith("/") and rel.startswith(z))), None)


def _docstrings(tree: ast.AST) -> set[int]:
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                out.add(id(body[0].value))
    return out


def hits(code: str, names: frozenset[str]) -> list[tuple[int, str]]:
    """(строка, таблица) каждого литерала, где таблица из `names` стоит на месте таблицы."""
    tree = ast.parse(code)
    skip = _docstrings(tree)
    inner = {id(v) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for v in n.values}
    out = []
    for node in ast.walk(tree):
        if id(node) in skip or id(node) in inner:
            continue
        if isinstance(node, ast.JoinedStr):
            text = "".join(v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else "?"
                           for v in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
        else:
            continue
        found = {m.group(1) for m in _PLACE.finditer(text)} & names
        out.extend((node.lineno, t) for t in sorted(found))
    return out


def _scan() -> dict[tuple[str, str], list[int]]:
    names = tables()
    found: dict[tuple[str, str], list[int]] = {}
    for root in ROOTS:
        for path in sorted((REPO / root).rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(REPO).as_posix()
            for line, table in hits(path.read_text(encoding="utf-8"), names):
                found.setdefault((rel, table), []).append(line)
    return found


def problems(found: dict[tuple[str, str], list[int]], exceptions: dict) -> list[str]:
    return [f"{f}:{lines[0]}: таблица {t} в SQL мимо её модуля — спроси хранилище владельца "
            "(или внеси в EXCEPTIONS с причиной)"
            for (f, t), lines in sorted(found.items())
            if not _module_store(f) and _zone_of(f) is None and (f, t) not in exceptions]


def stale(found: dict[tuple[str, str], list[int]], exceptions: dict) -> list[str]:
    out = [f"{f}: таблица {t} в SQL больше не встречается — сними строку"
           for (f, t) in sorted(exceptions) if (f, t) not in found]
    out += [f"{f}: в зоне {_zone_of(f)} — исключение не нужно" for (f, _t) in sorted(exceptions) if _zone_of(f)]
    out += [f"{f}: хранилище модуля — исключение не нужно" for (f, _t) in sorted(exceptions) if _module_store(f)]
    used = {_zone_of(f) for (f, _t) in found}
    out += [f"зона {z}: запросов к таблицам забора там больше нет — сними её" for z in ZONES if z not in used]
    return out


# ── сторож ───────────────────────────────────────────────────────────────────

def test_module_tables_stay_in_module_stores_and_named_places():
    bad = problems(_scan(), EXCEPTIONS)
    assert not bad, "таблицы модулей в SQL мимо модуля:\n" + "\n".join(bad)


def test_the_exceptions_and_zones_only_shrink():
    old = stale(_scan(), EXCEPTIONS)
    assert not old, "перечень исключений или зон устарел:\n" + "\n".join(old)


def test_every_line_says_why_and_every_zone_exists():
    assert all(len(why) >= 10 for why in {**ZONES, **EXCEPTIONS}.values())
    missing = [z for z in ZONES if not (REPO / z).exists()]
    assert not missing, f"зоны нет в дереве — сторож смотрит не туда: {missing}"


def test_the_fence_covers_every_owner_it_names():
    """У каждого модуля забора в реестре есть таблица: опечатка в имени владельца
    молча сузила бы забор."""
    reg = owners.load()
    names = tables(reg)
    for owner in OWNERS:
        assert any(r.owner == owner and r.name in names for r in reg.records), owner


# ── сторож сторожа ───────────────────────────────────────────────────────────

_T = frozenset({"client_quota", "clients", "st_mail", "client_pause"})


@pytest.mark.parametrize("code, want", [
    ('con.execute("SELECT traffic_limit FROM client_quota WHERE client_id = ?", (1,))\n', ["client_quota"]),
    ('q = ("SELECT id "\n     "FROM clients WHERE id = ?")\n', ["clients"]),
    ('q = f"UPDATE client_pause SET pause_mode = ? WHERE client_id = {cid}"\n', ["client_pause"]),
    ('q = "insert or ignore into client_pause (client_id) values (?)"\n', ["client_pause"]),
    ('q = "DELETE FROM st_mail WHERE key = ?"\n', ["st_mail"]),
    ('q = "SELECT d.id FROM devices d JOIN clients c ON c.id = d.client_id"\n', ["clients"]),
    ('q = "ALTER TABLE client_quota ADD COLUMN x"\n', ["client_quota"]),
    ('q = "SELECT id FROM clients_v WHERE id = ?"\n', []),
    ('q = "SELECT client_quota FROM other"\n', []),
    ('q = f"UPDATE {table} SET a = ?"\n', []),
    ('row = {"client_quota": 5}\n', []),
    ('# SELECT * FROM clients — слово в комментарии\nx = 1\n', []),
    ('def f():\n    """Читает: SELECT * FROM client_quota."""\n', []),
    ('msg = "clients from the pool"\n', []),
])
def test_the_scan_sees_table_places_and_not_mentions(code, want):
    assert [t for _l, t in hits(code, _T)] == want, code


def test_the_guard_catches_newcomers_and_stale_lines():
    exc = {("awgbot/bot/x.py", "clients"): "образец исключения"}
    found = {("awgbot/bot/x.py", "clients"): [3], ("awgbot/infra/db/clients.py", "clients"): [5],
             **{(z + ("x.py" if z.endswith("/") else ""), "clients"): [1] for z in ZONES}}
    assert problems(found, exc) == [] and stale(found, exc) == []
    assert problems({**found, ("awgbot/domain/services/agentports_x.py", "client_quota"): [7]}, exc)
    assert problems({**found, ("awgbot/bot/x.py", "client_pause"): [9]}, exc), "исключение — по таблице, не по файлу"
    assert problems({("awgbot/agent/traffic/store.py", "client_quota"): [1]}, {}) == [], "хранилище модуля"
    assert problems({("awgbot/agent/kernel/store.py", "client_quota"): [1]}, {}), "ядро — не хранилище модуля"
    assert stale({k: v for k, v in found.items() if k[0] != "awgbot/bot/x.py"}, exc)
    assert stale(found, {**exc, ("awgbot/infra/db/clients.py", "clients"): "в зоне"})
    lonely = {k: v for k, v in found.items() if not k[0].startswith("awgbot/util/rsvjrn/")}
    assert any("awgbot/util/rsvjrn/" in s for s in stale(lonely, exc)), "зона без запросов"
