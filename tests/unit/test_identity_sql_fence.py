"""Unit: колонки идентичности — Telegram-аккаунт профиля и его имя, коды
приглашения и передачи устройства, администратор второго сервера пары — в SQL
стоят только в слое базы и у операторов всей базы.

Где хранится, кто чей в Telegram и какой код открыт, знает слой базы
(`awgbot/infra/db`); остальной код спрашивает его методами (`get_client_by_tg`,
`reserve_peer_admin_id`, `profiles_besides_tg` …), тесты — помощником
`tests/identkit.py`. Операторы всей базы — журнал пары, слияние копий, пакет
реплики — переносят таблицы целиком и знают их колонки по должности.

Цена ошибки: запрос по колонке в обработчике или тесте — при смене хранения
идентичности он не находит профиль (или находит не тот), и править приходится
десятки мест вызова вместо одного слоя.

Что ловится: строковый литерал `.py` (с неявной склейкой и постоянными частями
f-строки) со словом SQL и именем колонки целым словом. Не ловятся докстринги,
комментарии, поля модели (`client.tg_id`) и строки без SQL. Исключения —
закрытым перечнем с причиной; исключение, которому больше нечего прикрывать, —
красное.
"""
from __future__ import annotations

import ast
import pathlib
import re

import pytest

pytestmark = pytest.mark.unit

REPO = pathlib.Path(__file__).resolve().parents[2]
SELF = pathlib.Path(__file__).resolve().relative_to(REPO).as_posix()
ROOTS = ("awgbot", "tools", "tests")

COLUMNS = ("tg_id", "tg_name", "tg_name_at", "tg_username", "invite_code", "friend_code", "friend_status",
           "peer_admin_id")
_COL = re.compile(r"\b(" + "|".join(COLUMNS) + r")\b")
_SQL = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE|WHERE|FROM|JOIN|VALUES|SET|ORDER\s+BY|ALTER|CREATE|DROP)\b", re.I)

# путь (файл или каталог с «/» на конце) → почему там колонки законны
ZONES = {
    "awgbot/infra/db/": "слой базы — единственный, кто знает, где лежит идентичность",
    "awgbot/util/rsvjrn/": "журнал пары: события строк таблиц целиком, правила колонок при споре",
    "awgbot/domain/backup/merge/": "слияние копий: таблицы целиком и правила колонок",
    "awgbot/util/rsvpkg/": "пакет реплики: копия базы и её очистка целиком",
    "awgbot/agent/kernel/steps/s001/": "шаг схемы 1: читает прежние колонки базы 4.2 и переносит их в идентичность",
    "tests/identkit.py": "помощник тестов — тот же слой для тестов",
    SELF: "сам сторож: образцы находок",
}

_BEFORE_STEP = "правит базу 4.2.0 до шага схемы — случаи сверх наборов, колонки там прежние"

# (файл, колонка) → почему литерал с ней здесь оставлен
EXCEPTIONS = {
    ("tests/fixtures/db420/build.py", "tg_id"): "строит базы 4.2.0 — вход шага схемы, колонки там прежние",
    ("tests/fixtures/db420/build.py", "invite_code"): "строит базы 4.2.0 — вход шага схемы, колонки там прежние",
    ("tests/fixtures/db420/build.py", "friend_code"): "строит базы 4.2.0 — вход шага схемы, колонки там прежние",
    ("tests/unit/test_db420_fixtures.py", "tg_id"): "сверяет базы 4.2.0 с манифестами — схема их прежняя",
    ("tests/unit/test_db420_fixtures.py", "tg_username"): "сверяет базы 4.2.0 с манифестами — схема их прежняя",
    ("tests/unit/test_db420_fixtures.py", "invite_code"): "сверяет базы 4.2.0 с манифестами — схема их прежняя",
    ("tests/unit/test_db420_fixtures.py", "friend_code"): "сверяет базы 4.2.0 с манифестами — схема их прежняя",
    ("tests/unit/test_db420_fixtures.py", "peer_admin_id"): "сверяет базы 4.2.0 с манифестами — схема их прежняя",
    ("tests/integration/test_migrate_420_identity.py", "tg_id"): _BEFORE_STEP,
    ("tests/integration/test_migrate_420_identity.py", "invite_code"): _BEFORE_STEP,
    ("tests/integration/test_migrate_420_identity.py", "friend_code"): _BEFORE_STEP,
    ("tests/integration/test_migrate_420_identity.py", "friend_status"): _BEFORE_STEP,
    ("tests/integration/test_migrate_420_identity.py", "peer_admin_id"): _BEFORE_STEP,
    ("tests/integration/test_reserve_merge.py", "tg_username"):
        "слияние по общим колонкам с репликой прежнего выпуска: колонка без пары и есть предмет проверки",
    ("tests/integration/test_reserve_jrn_rebase.py", "invite_code"):
        "спор журнала по секретной колонке кода приглашения: имя колонки — предмет проверки",
}


def _in_zone(rel: str) -> bool:
    return any(rel == z or (z.endswith("/") and rel.startswith(z)) for z in ZONES)


def _docstrings(tree: ast.AST) -> set[int]:
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                out.add(id(body[0].value))
    return out


def hits(code: str) -> list[tuple[int, str]]:
    """(строка, колонка) каждого SQL-литерала с колонкой идентичности."""
    tree = ast.parse(code)
    skip = _docstrings(tree)
    inner = {id(v) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for v in n.values}
    out = []
    for node in ast.walk(tree):
        if id(node) in skip or id(node) in inner:
            continue
        if isinstance(node, ast.JoinedStr):
            text = "".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
        else:
            continue
        if not _SQL.search(text):
            continue
        out.extend((node.lineno, c) for c in sorted(set(_COL.findall(text))))
    return out


def _scan() -> dict[tuple[str, str], list[int]]:
    found: dict[tuple[str, str], list[int]] = {}
    for root in ROOTS:
        for path in sorted((REPO / root).rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(REPO).as_posix()
            if _in_zone(rel):
                continue
            for line, col in hits(path.read_text(encoding="utf-8")):
                found.setdefault((rel, col), []).append(line)
    return found


def problems(found: dict[tuple[str, str], list[int]], exceptions: dict) -> list[str]:
    return [f"{f}:{lines[0]}: колонка {col} в SQL — спроси слой базы (`awgbot/infra/db`), в тесте — "
            "`tests/identkit.py` (или внеси в EXCEPTIONS с причиной)"
            for (f, col), lines in sorted(found.items()) if (f, col) not in exceptions]


def stale(found: dict[tuple[str, str], list[int]], exceptions: dict) -> list[str]:
    out = [f"{f}: колонка {col} в SQL больше не встречается — сними строку"
           for (f, col) in sorted(exceptions) if (f, col) not in found]
    out += [f"{f}: в зоне {z} — исключение не нужно" for (f, _c) in sorted(exceptions)
            for z in ZONES if f == z or (z.endswith("/") and f.startswith(z))]
    return out


def test_identity_columns_stay_in_the_database_layer():
    bad = problems(_scan(), EXCEPTIONS)
    assert not bad, "колонки идентичности вне слоя базы:\n" + "\n".join(bad)


def test_the_exceptions_only_shrink():
    old = stale(_scan(), EXCEPTIONS)
    assert not old, "перечень исключений устарел:\n" + "\n".join(old)


def test_every_line_says_why_and_every_zone_exists():
    assert all(len(why) >= 10 for why in {**ZONES, **EXCEPTIONS}.values())
    missing = [z for z in ZONES if not (REPO / z).exists()]
    assert not missing, f"зоны нет в дереве — сторож смотрит не туда: {missing}"


@pytest.mark.parametrize("code, want", [
    ('con.execute("SELECT id FROM clients WHERE tg_id = ?", (1,))\n', ["tg_id"]),
    ('q = ("SELECT id FROM clients "\n     "WHERE invite_code = ?")\n', ["invite_code"]),
    ('q = f"UPDATE clients SET tg_username = ? WHERE id = {cid}"\n', ["tg_username"]),
    ('q = "select friend_code from device_friend"\n', ["friend_code"]),
    ('q = "ALTER TABLE clients DROP COLUMN tg_name"\n', ["tg_name"]),
    ('q = "SELECT tg_name_at, peer_admin_id FROM x"\n', ["peer_admin_id", "tg_name_at"]),
    ('if client.tg_id == admin:\n    pass\n', []),
    ('x = getattr(c, "tg_id", 0)\n', []),
    ('row = {"tg_id": 5}\n', []),
    ('# SELECT tg_id FROM clients — слово в комментарии\nx = 1\n', []),
    ('def f():\n    """Ищет профиль: SELECT по tg_id."""\n', []),
    ('msg = "tg_id профиля сменился"\n', []),
    ('q = "SELECT friend_tg_id, holder_tg_id FROM v"\n', []),
])
def test_the_scan_sees_sql_and_not_model_fields(code, want):
    assert [c for _l, c in hits(code)] == want, code


def test_the_guard_catches_newcomers_and_stale_lines():
    exc = {("tests/unit/test_x.py", "tg_id"): "образец исключения"}
    found = {("tests/unit/test_x.py", "tg_id"): [3]}
    assert problems(found, exc) == [] and stale(found, exc) == []
    assert problems({**found, ("awgbot/bot/x.py", "invite_code"): [7]}, exc)
    assert problems({**found, ("tests/unit/test_x.py", "tg_name"): [9]}, exc), "исключение — по колонке, не по файлу"
    assert stale({}, exc)
    assert stale(found, {**exc, ("awgbot/infra/db/clients.py", "tg_id"): "в зоне"})
