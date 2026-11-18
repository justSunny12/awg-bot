"""dbnames.py — имена таблиц и колонок базы по реестру владения: что операторы всей базы обязаны знать
о строках одинаково.

Журнал пары, слияние при возврате, реплика пакета и уборка историй берут перечни отсюда, а сюда
они приходят из записей `[db.*]` реестра (`proto/owners.toml`): какие строки общие для пары
(`rows`), у каких таблиц свой номер строки и в каком порядке их переносить (`id`), кто на номер
ссылается (`refs`), за какие значения спорят строки двух сторон (`unique`), какие колонки данных
хоста второй стороне не едут (`trim`) и какие таблицы — истории (`history`). Рукописных перечней
здесь нет: таблица, которую реестр не описал, не существует ни для одного из них.
"""
from __future__ import annotations

import functools
from typing import Final, Mapping

from awgbot.proto import owners

# Ссылка на номер: (таблица, колонка, условие). Условие — (колонка, значение) той же строки: цель
# кода — профиль или устройство, смотря чей это код; `None` — ссылка всегда.
Ref = tuple[str, str, "tuple[str, str] | None"]


@functools.lru_cache(maxsize=1)
def history_tables() -> tuple[tuple[str, str], ...]:
    """Таблицы истории и колонка момента архивации — по порядку реестра."""
    return tuple((r.name, r.facts.history_at) for r in owners.load().of_kind("db") if r.facts.history_at)


@functools.lru_cache(maxsize=1)
def host_trimmed() -> Mapping[str, Mapping[str, object]]:
    """Данные хоста, которые второй стороне не едут ни репликой, ни событиями журнала: таблица →
    {колонка: значение в реплике}."""
    return {r.name: dict(r.facts.trim) for r in owners.load().of_kind("db") if r.facts.trim}


# ── строки, общие для пары ───────────────────────────────────────────────────
# Общая — строка, у которой каждая названная колонка несёт одно из значений. Остальные строки —
# этого хоста (привязка `cli:root`, код администратора). Одно условие читают все трое — захват и
# запрет журнала, очистка реплики, слияние: строка, которую один счёл общей, а другой местной, либо
# уехала бы гостю, либо стёрлась бы при возврате как «удалённая на резерве».

@functools.lru_cache(maxsize=1)
def shared_rows() -> Mapping[str, Mapping[str, tuple[str, ...]]]:
    """Таблица → {колонка: значения общих строк}; таблицы без условия — общие все строки."""
    return {r.name: dict(r.rows) for r in owners.load().of_kind("db") if r.rows}


def rows_sql(table: str, side: str = "") -> str:
    """Условие общей строки текстом SQL (`side` — `NEW`, `OLD` или имя таблицы впереди колонки);
    пусто — общие все строки. Имена и значения проверены по форме реестром."""
    cond = shared_rows().get(table)
    if not cond:
        return ""
    dot = f"{side}." if side else ""
    return " AND ".join(f'{dot}"{col}" IN (' + ", ".join(f"'{v}'" for v in values) + ")"
                        for col, values in cond.items())


def rows_ok(table: str, values: Mapping[str, object] | None, *, partial: bool = False) -> bool:
    """Строка с такими значениями — общая. `partial` — образ неполный (правка несёт не все колонки):
    судить только по колонкам, которые в нём есть."""
    cond = shared_rows().get(table)
    if not cond:
        return True
    have = values or {}
    return all((partial and col not in have) or have.get(col) in allowed for col, allowed in cond.items())


# ── номера строк, ссылки, уникальность ───────────────────────────────────────

@functools.lru_cache(maxsize=1)
def own_id() -> tuple[str, ...]:
    """Таблицы со своим номером строки, в порядке переноса: родитель раньше того, кто на него
    ссылается (меньший `order`). Строка, заведённая обеими сторонами под одним номером, — две
    разные: при переносе одна получает новый номер, ссылки на неё переписываются."""
    rows = [r for r in owners.load().of_kind("db") if r.facts.id_column]
    return tuple(r.name for r in sorted(rows, key=lambda r: r.facts.id_order))


@functools.lru_cache(maxsize=1)
def refs() -> Mapping[str, tuple[Ref, ...]]:
    """Родитель → ссылки на его номер (таблица, колонка, условие) — по порядку реестра."""
    out: dict[str, list[Ref]] = {}
    for rec in owners.load().of_kind("db"):
        for ref in rec.facts.refs:
            out.setdefault(ref.table, []).append((rec.name, ref.column, ref.when))
    return {parent: tuple(items) for parent, items in out.items()}


@functools.lru_cache(maxsize=1)
def unique() -> Mapping[str, tuple[tuple[str, ...], ...]]:
    """Уникальные значения (колонка или несколько вместе), за которые спорят строки двух сторон.
    Последняя колонка набора — та, что называет спор в отчёте (аккаунт, а не поставщик)."""
    return {r.name: r.facts.unique for r in owners.load().of_kind("db") if r.facts.unique}


def refs_from(table: str) -> list[tuple[str, str, "tuple[str, str] | None"]]:
    """Ссылки из строк таблицы: (родитель, колонка, условие)."""
    return [(parent, col, cond) for parent, items in refs().items() for t, col, cond in items if t == table]


def ref_holds(cond: "tuple[str, str] | None", values: Mapping[str, object]) -> bool:
    """Ссылка с условием действует в этой строке."""
    return cond is None or values.get(cond[0]) == cond[1]


# те же перечни постоянными — читателям, которым они нужны при импорте (условия триггеров журнала)
ROWS: Final = shared_rows()
OWN_ID: Final = own_id()
REFS: Final = refs()
UNIQUE: Final = unique()
HOST_TRIMMED: Final = host_trimmed()
HISTORY_TABLES: Final = tuple(name for name, _ in history_tables())

__all__ = ["HISTORY_TABLES", "HOST_TRIMMED", "OWN_ID", "REFS", "ROWS", "Ref", "UNIQUE", "history_tables", "host_trimmed", "own_id", "ref_holds", "refs", "refs_from", "rows_ok", "rows_sql",
           "shared_rows", "unique"]
