"""schema.py — описание таблиц у модулей-владельцев и сбор схемы роли.

Таблицы описывает хранилище владельца (`agent/<модуль>/store/schema.py`: `TABLES`, `HISTORIES`),
ядро только собирает: модули роли в порядке слоёв, затем службы ядра (`action_log`,
`kernel_idem`, `ev_outbox`), затем таблицы состояния по записям `[state.*]` реестра. Своего перечня
таблиц у ядра нет.

Ядро знает только схему 5.x. Свежая база создаётся целиком (`create`) и получает номер схемы
`migrate.BASE` — номер схемы выпуска 5.0.0; шаги между выпусками 5.x — `migrate.STEPS` (в 5.0.0 их
нет). Базы прежних линий ядро не открывает (`errors.SchemaForeignError`): данные 4.2.x переносит
отдельная программа переноса — она строит новую базу рядом тем же `collect` + `create` и
наполняет её; модули о переносе не знают ничего, частей шага схемы у них нет.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Sequence

from .wiring import ModuleDef


@dataclass(frozen=True)
class Table:
    """Одна таблица модуля: операторы создания (таблица, затем её индексы), по одному."""
    name: str
    statements: tuple[str, ...]


@dataclass(frozen=True)
class History:
    """Таблица истории модуля: колонка момента архивации. Строки старше
    `app.history.retention_years` убирает суточный такт ядра `kernel.history_purge` порциями."""
    table: str
    at: str


def collect(defs: Sequence[ModuleDef]) -> tuple[Table, ...]:
    """Таблицы модулей роли в порядке слоёв (`<модуль>.store.schema.TABLES`), затем службы ядра,
    затем таблицы состояния по записям `state` реестра. Имя занято дважды или таблицы нет в
    реестре — `wiring.AssemblyError`."""
    ...


def histories(defs: Sequence[ModuleDef]) -> tuple[History, ...]:
    """Таблицы истории модулей роли — такту `kernel.history_purge`."""
    ...


def create(con: sqlite3.Connection, tables: Sequence[Table]) -> None:
    """Свежая база: по одному оператору, затем номер схемы — последний (`migrate.latest()`:
    `BASE` плюс число шагов 5.x) той же транзакцией. Зовут: старт службы на пустой базе и
    программа переноса на базе, которую она строит рядом."""


def ensure(con: sqlite3.Connection, tables: Sequence[Table]) -> tuple[str, ...]:
    """Чего нет — досоздать; ответ — имена досозданных."""
    ...


__all__ = ["History", "Table", "collect", "create", "ensure", "histories"]
