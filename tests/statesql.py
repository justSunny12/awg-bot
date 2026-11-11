"""Состояние «ключ → строка» сырым SQL — для тестов.

Продукт ходит к состоянию через шов (`awgbot/agent/kernel/state.py`). Тесту
бывает нужно обратное: посмотреть, что на самом деле лежит в файле базы, или
подложить строку мимо продукта (мимо его кэша, отметок транзакции и сверки
ключа с реестром владения) — на сыром соединении, в присоединённой базе, в
копии. Где лежит ключ, знает только шов; здесь — его раскладка и прямой SQL
по ней, без строгого режима: ключ, выдуманный тестом, ложится туда же, куда
шов кладёт ключи без владельца.

`con` — соединение или курсор sqlite3; `schema` — имя присоединённой базы.
"""
from __future__ import annotations

import sqlite3

from awgbot.agent.kernel import state as _state
from awgbot.agent.kernel import tables as _tables

STAMP = "2026-01-01T00:00:00+03:00"       # время записи строк, подложенных тестом


def table(key: str, schema: str = "") -> str:
    """Таблица базы, в которой лежит ключ."""
    name = _state.event_table(_state.WIRE, {"key": key})
    return f"{schema}.{name}" if schema else name


def names() -> tuple[str, ...]:
    """Все таблицы состояния."""
    return tuple(t.name for t in _state.tables())


def create(con) -> None:
    """Таблицы состояния на пустом соединении (тест собирает базу руками)."""
    _tables.ensure_state(con)


def row(con, key: str, schema: str = ""):
    """Строка `(значение,)` ключа или None — как `fetchone()` прежнего запроса по ключу."""
    return con.execute(f"SELECT value FROM {table(key, schema)} WHERE key = ?", (key,)).fetchone()


def get(con, key: str, schema: str = "") -> str | None:
    found = row(con, key, schema)
    return None if found is None else found[0]


def insert(con, key: str, value: str, schema: str = "") -> None:
    """Новая строка; ключ занят — `sqlite3.IntegrityError`."""
    con.execute(f"INSERT INTO {table(key, schema)} (key, value, updated_at) VALUES (?, ?, ?)", (key, value, STAMP))


def put(con, key: str, value: str, schema: str = "") -> None:
    """Строка с заменой значения."""
    con.execute(f"INSERT INTO {table(key, schema)} (key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value, STAMP))


def update(con, key: str, value: str, schema: str = "") -> None:
    con.execute(f"UPDATE {table(key, schema)} SET value = ? WHERE key = ?", (value, key))


def delete(con, key: str, schema: str = "") -> None:
    con.execute(f"DELETE FROM {table(key, schema)} WHERE key = ?", (key,))


def items(con, schema: str = "") -> dict[str, str]:
    """Всё состояние базы: ключ → значение."""
    out: dict[str, str] = {}
    for name in names():
        out.update(con.execute(f"SELECT key, value FROM {schema + '.' if schema else ''}{name}").fetchall())
    return out


def keys(con, prefix: str = "", schema: str = "") -> list[str]:
    """Ключи базы (с таким началом — дословно), по алфавиту."""
    return sorted(k for k in items(con, schema) if k.startswith(prefix))


def count(con, prefix: str = "", schema: str = "") -> int:
    return len(keys(con, prefix, schema))


def delete_prefix(con, prefix: str) -> None:
    for name in names():
        con.execute(f"DELETE FROM {name} WHERE substr(key, 1, {len(prefix)}) = ?", (prefix,))


def of_file(path) -> dict[str, str]:
    """Всё состояние файла базы — отдельным сырым соединением."""
    con = sqlite3.connect(str(path))
    try:
        return items(con)
    finally:
        con.close()
