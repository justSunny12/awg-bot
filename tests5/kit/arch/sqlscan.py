"""Разбор литералов SQL для сторожей владения таблицами (`tests5/arch/test_store.py`,
`tests5/arch/test_sql_fence.py`).

Литерал — строковая константа файла, кроме описаний (докстрингов); f-строка —
её текст с «?» на месте подстановок, части f-строки отдельно не считаются.
Таблица ищется по месту в запросе: после INSERT INTO, REPLACE INTO, UPDATE,
DELETE FROM, CREATE/ALTER/DROP TABLE — запись; после FROM и JOIN — чтение.
Имя схемы впереди (`main.devices`, `temp.x`) — не таблица: таблица — имя после
точки. `UPDATE OF колонка` (условие триггера) и `UPDATE … SET` — не таблицы;
имя со скобкой вплотную — табличная функция (`json_each(…)`); имя из `WITH x AS (…)`
— таблица запроса, а не базы.

Растяжка против невнимательности: запрос, собранный из частей без этих слов, и
имя таблицы подстановкой (`f"UPDATE {table} …"`) сторож не видит.
"""
from __future__ import annotations

import ast
import re

from .paths import parsed

_SCHEMA = r"(?:(?:main|temp)\s*\.\s*)?"
_NAME = r"([A-Za-z_][A-Za-z0-9_]*)\b"
WRITE = re.compile(
    r"\b(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|REPLACE\s+INTO|UPDATE(?:\s+OR\s+\w+)?|DELETE\s+FROM"
    r"|CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE(?:\s+IF\s+NOT\s+EXISTS)?|ALTER\s+TABLE|DROP\s+TABLE(?:\s+IF\s+EXISTS)?)"
    r"\s+(?!(?:SET|OF)\b)" + _SCHEMA + _NAME + r"(?!\s*\.)", re.IGNORECASE)
# имя со скобкой вплотную — табличная функция (`json_each(…)`), а не таблица
READ = re.compile(r"\b(?:FROM|JOIN)\s+" + _SCHEMA + _NAME + r"(?!\()(?!\s*\.)", re.IGNORECASE)
CTE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s+AS\s*(?:NOT\s+MATERIALIZED\s*|MATERIALIZED\s*)?\(", re.IGNORECASE)
SQL = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE|REPLACE|CREATE|ALTER|DROP)\b")


def literals(src: str) -> list[tuple[int, str]]:
    """Строковые литералы файла, кроме описаний; f-строка — её текст с «?» на месте подстановок."""
    tree = parsed(src)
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
    return sorted(out, key=lambda x: x[0])


def tables(text: str, *, need_sql: bool = True) -> tuple[set[str], set[str]]:
    """(пишет, читает) — таблицы литерала по местам в запросе. `need_sql` — литерал без слова
    SQL пуст (хранилищу незнакомое имя — уже находка, слово «from» в прозе ею быть не должно);
    без него видна и часть запроса, склеенная из кусков (`… c JOIN client_quota q …`) —
    так смотрит забор, которому важны только таблицы реестра. Таблицы запроса
    (`WITH x AS (…)`) в чтение не идут."""
    if need_sql and SQL.search(text.upper()) is None:
        return set(), set()
    local = {m.group(1).lower() for m in CTE.finditer(text)}
    written = {m.group(1) for m in WRITE.finditer(text)}
    read = {m.group(1) for m in READ.finditer(text)} - written
    return written, {t for t in read if t.lower() not in local}
