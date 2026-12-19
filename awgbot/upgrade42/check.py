"""check.py — незнакомое в данных 4.2.0: находка — причина не начинать перенос.

Знакомо только то, что есть в описи (`catalog`): таблица или колонка, которой в ней нет, иначе пропала бы молча.
Находка несёт имя, значения — никогда.
"""
from __future__ import annotations

from typing import Final, Literal, NamedTuple, get_args

from .catalog import Role, tables
from .source.db import Base, Shape

# порядок видов — порядок находок в отказе; missing — в базе нет того, что у 4.2.0 есть всегда
Kind = Literal["table", "column", "missing", "object", "rows"]
_ORDER: Final[tuple[str, ...]] = get_args(Kind)


class Finding(NamedTuple):
    kind: Kind
    name: str

    def __str__(self) -> str:
        return f"{self.kind}:{self.name}"


def _form(shape: Shape) -> list[Finding]:
    out = [Finding("table", t) for t in shape.tables.keys() - tables.COLUMNS.keys()]
    out += [Finding("object", f"{kind}:{name}") for kind, name in shape.objects]
    for table, known in tables.COLUMNS.items():
        have = shape.tables.get(table)
        if have is None:
            out.append(Finding("missing", table))
            continue
        out += [Finding("column", f"{table}.{c}") for c in set(have) - set(known)]
        out += [Finding("missing", f"{table}.{c}") for c in set(known) - set(have)]
    return out


def _people(base: Base) -> list[Finding]:
    """Строки в таблицах людей на шлюзе сверх тех, что 4.2.0 кладёт на старте."""
    service = [r["id"] for r in base.rows("clients", ("id", "is_service")) if r["is_service"] == 1][:1]
    extra = set()
    for table in tables.PEOPLE:
        if table == "clients":
            owner = "id"
        elif table in tables.SERVICE_OWNED:
            owner = "client_id"
        else:
            owner = ""
        column = owner or tables.COLUMNS[table][0]
        if any(not owner or r[column] not in service for r in base.rows(table, (column,))):
            extra.add(table)
    return [Finding("rows", t) for t in extra]


def unknown(base: Base, role: Role) -> tuple[Finding, ...]:
    """Все находки: по видам, внутри вида — по имени. Строки людей на шлюзе судим, только когда форма базы знакома."""
    found = _form(base.shape())
    if role == "gateway" and not found:
        found += _people(base)
    return tuple(sorted(found, key=lambda f: (_ORDER.index(f.kind), f.name)))
