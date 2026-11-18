"""migrate.py — номер схемы базы и шаги между выпусками 5.x.

Механика: номер схемы — `PRAGMA user_version`,
редакция последнего пройденного шага — `PRAGMA application_id` той же транзакцией; шаг исполняется
целиком и один раз, в одной транзакции; шаг без внешних ключей (`Step.fk_off`) — ключи выключены на
соединении до транзакции, перед коммитом `PRAGMA foreign_key_check`; счёт шага (`Tally`) обязан
сойтись. Какие базы ядро принимает:

- пустая (таблиц нет) — не переход: схему целиком создаёт `schema.create`, номер — `latest()`;
- номер схемы `BASE` и выше — база 5.x: шаги старше её номера, по одному; номер больше `latest()`
  — `SchemaAheadError` (её оставил более новый код); номер последний, редакция не та —
  `SchemaRevError`;
- номер 0, а таблицы есть: нет главной таблицы — `SchemaPartialError` (первый старт оборвался
  посреди создания); главная есть — `SchemaForeignError` (база прежней линии: такую базу ядро не
  открывает и не переделывает — данные 4.2.x переносит программа переноса, строя новую базу рядом).

Шагов 4.2.0 → 5.0.0 и их частей у модулей нет. Шаг между выпусками 5.x — `Step` с номером `BASE + 1` и
далее, файлом `kernel/steps/sNNN.py`; шаг, вошедший в выпущенную сборку, больше не правится. В 5.0.0
`STEPS` пуст.

Где зовётся `run`. Только на старте службы, до первого обращения к данным. Гостевой экземпляр шагов не
исполняет (его база — реплика второго сервера: схема старше кода — серверы на разных выпусках, отказ);
инструменты терминала — тоже (`require_current`: база с прежним номером — «сначала запусти сервис»).
"""
from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field
from typing import Callable, Final, Mapping, Sequence

from .db import Kernel

BASE: Final = 1                                         # номер схемы выпуска 5.0.0: её создаёт `schema.create`
ANCHOR_TABLE: Final = "clients"                         # есть она — схема создана, а не начата


@dataclass(frozen=True)
class Tally:
    """Счёт шага по одной таблице: сколько строк было до шага и куда делась каждая (`accounted`:
    имя исхода → число). Сходится, когда сумма исходов равна `before`."""
    before: int
    accounted: Mapping[str, int] = field(default_factory=dict)


Counts = Mapping[str, Tally]                            # таблица → её счёт


@dataclass(frozen=True)
class Ctx:
    """Что шаг получает кроме соединения: свой номер, журнал и операторы свежей схемы (шагу,
    который перестраивает таблицы). Администратора установки и прочих данных окружения у шага нет."""
    number: int
    log: logging.Logger
    schema: tuple[str, ...] = ()


# Шаг работает на соединении открытой транзакции и сам её не закрывает: ни `commit`, ни `executescript`.
# Столбцы — только по именам.
StepFn = Callable[[sqlite3.Connection, Ctx], Counts]


@dataclass(frozen=True)
class Step:
    number: int                                         # BASE + 1, BASE + 2, … подряд
    since: str                                          # выпуск 5.x, с которым шаг пришёл
    title: str
    run: StepFn
    fk_off: bool = False                                # шаг перестраивает таблицы-родители: без внешних ключей
    rev: int = 0                                        # редакция шага до выпуска; с выпуском замерзает


STEPS: Final[tuple[Step, ...]] = ()                     # шаги выпусков 5.x; в 5.0.0 — ни одного


def latest(steps: Sequence[Step] = STEPS) -> int:
    """Номер схемы, который знает код: `BASE` плюс число шагов."""
    ...


def run(kernel: Kernel, steps: Sequence[Step] = STEPS) -> int:
    """Довести базу до `latest()` (виды баз — шапка файла); ответ — сколько шагов исполнено. Отказ —
    `errors.MigrateError` и её наследники: база осталась как была, процесс не стартует."""
    ...


def require_current(con: sqlite3.Connection, steps: Sequence[Step] = STEPS) -> None:
    """Инструментам терминала: номер базы не последний — `SchemaBehindError` / `SchemaAheadError`;
    база прежней линии — `SchemaForeignError`."""


__all__ = ["ANCHOR_TABLE", "BASE", "Counts", "Ctx", "STEPS", "Step", "StepFn", "Tally", "latest", "require_current",
           "run"]
