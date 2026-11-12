"""
admit.py — часть пакета rsvjrn (см. __init__): что из событий второй стороны
вправе лечь в базу.

Событие — образ строки, и применитель кладёт его как есть. Классы колонок
(`classes`) у отправителя решают, что он захватывает; здесь тот же реестр
стоит на приёме. Без него запись события была бы записью в любую таблицу и
колонку базы: слоты шлюзов, пара, служебные ключи состояния, метка журнала —
а значения оттуда идут в конфиги линков и в окружение скриптов, которые
работают от root. Вторая сторона знает ключ журнала, но это не делает её
автором данных моего хоста.

Правило одно на оба направления и на перенос хвоста: событие принимается,
если отправитель такого направления мог его захватить (`triggers` строит
захват из тех же функций):

  таблица        из реестра и с колонками, которые отправитель захватывает;
                 история — только дописка и только от гостя
  колонки        чужие колонки из образа убираются (значения и прежние)
  ключ строки    только колонки первичного ключа; правка и удаление без
                 ключа не принимаются (без него они легли бы на все строки)
  строка         общая для пары (dbnames.ROWS): образ, назвавший строку этого
                 хоста (привязку не Telegram, код администратора), не принимается;
                 до существующей местной строки событие не дотянется и так —
                 применитель ставит то же условие в `WHERE`
  состояние      только ключи-решения (`STATE_DECISION`) и только значение
  счётчики       `month`, `period`, `tmerge` — как есть: числа и метка месяца

Отвергнутое событие номер не теряет: применитель записывает его без образа
и идёт дальше — иначе следующий вечно просил бы досылку одного и того же.
"""
from __future__ import annotations

import sqlite3
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Callable

from awgbot.agent.kernel import state as _state

from . import qname as _q
from .classes import STATE_DECISION, TABLES, captured_columns, history_captured

# Соседи прежнего слоя: имена ставит сборка прежнего пути (awgbot/util/rsvjrn) при импорте —
# модуль их не импортирует.
rows_ok: Any = None                                 # awgbot.util.dbnames.rows_ok

if TYPE_CHECKING:
    from .apply import Event

COUNTER_OPS = ("month", "period", "tmerge")
Sender = bool | Callable[["Event"], bool]       # отправитель — гость: да/нет или по событию (открытие: обе стороны)


class Schema:
    """Колонки и первичный ключ таблиц применителя — читаются по разу на пачку."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._seen: dict[str, tuple[list[str], set[str]]] = {}

    def of(self, table: str) -> tuple[list[str], set[str]]:
        if table not in self._seen:
            rows = list(self._conn.execute(f"PRAGMA main.table_info({_q(table)})"))
            self._seen[table] = ([r[1] for r in rows], {r[1] for r in rows if int(r[5])})
        return self._seen[table]


def _only(values: dict | None, allowed: set[str]) -> dict | None:
    return None if values is None else {c: v for c, v in values.items() if c in allowed}


def admit(ev: "Event", guest: bool, schema: Schema) -> tuple["Event | None", str]:
    """Событие отправителя (`guest` — он гость) → (событие без чужих колонок, "")
    или (None, причина)."""
    if ev.op in COUNTER_OPS:
        return ev, ""
    if ev.op not in ("I", "U", "D") or not isinstance(ev.k, dict):
        return None, "операция не из журнала"
    if not all(isinstance(v, (dict, type(None))) for v in (ev.c, ev.o)):
        return None, "образ строки не по форме"
    # состояние на проводе — одним прежним именем; таблицы состояния базы на провод не выходят
    if ev.t != _state.WIRE and (ev.t not in TABLES or ev.t in _state.table_names()):
        return None, "таблица не из журнала"
    if ev.t == _state.WIRE:
        if set(ev.k) != {"key"} or ev.k["key"] not in STATE_DECISION:
            return None, "ключ состояния не из решений"
        return replace(ev, c=_only(ev.c, {"value"}), o=_only(ev.o, {"value"})), ""
    cols, pk = schema.of(ev.t)
    if not cols:
        return ev, ""                                    # таблицы здесь нет — применитель скажет сам
    if history_captured(ev.t, guest):
        if ev.op != "I" or ev.k:
            return None, "история принимается только допиской"
        body = set(cols) - pk
        return replace(ev, c=_only(ev.c, body), o=None), ""
    cap = set(captured_columns(ev.t, cols, guest))
    if not cap:
        return None, "таблицу это направление не передаёт"
    if not set(ev.k) <= pk:
        return None, "ключ строки не из первичного ключа"
    if ev.op in ("U", "D") and not ev.k:
        return None, "правка без ключа строки"
    # вставка обязана назвать общую строку целиком; правка и удаление — не назвать местную
    if not rows_ok(ev.t, ev.c, partial=ev.op != "I") or not rows_ok(ev.t, ev.o, partial=True):
        return None, "строка не из общих"
    return replace(ev, c=_only(ev.c, cap), o=_only(ev.o, cap)), ""


def of_sender(sender: Sender, ev: "Event") -> bool:
    return bool(sender(ev)) if callable(sender) else bool(sender)
