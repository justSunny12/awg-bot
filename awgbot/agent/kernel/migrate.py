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
from .errors import (MigrateError, SchemaAheadError, SchemaBehindError, SchemaForeignError, SchemaPartialError,
                     SchemaRevError, StepFailedError, StepTableError, StepUnbalancedError)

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

log = logging.getLogger("awgbot.kernel")


# ── номер и вид базы ─────────────────────────────────────────────────────────

def user_version(con: sqlite3.Connection) -> int:
    return int(con.execute("PRAGMA user_version").fetchone()[0])


def _set_user_version(con: sqlite3.Connection, number: int) -> None:
    """Номер пишется в заголовок базы той же транзакцией, что и данные шага: откат шага возвращает
    и номер. PRAGMA не принимает подстановок — число вписывается в текст, поэтому только `int`."""
    con.execute(f"PRAGMA user_version = {int(number)}")


def revision(con: sqlite3.Connection) -> int:
    return int(con.execute("PRAGMA application_id").fetchone()[0])


def _set_revision(con: sqlite3.Connection, rev: int) -> None:
    """Редакция последнего пройденного шага — в заголовок базы, той же транзакцией, что номер
    схемы и данные шага."""
    con.execute(f"PRAGMA application_id = {int(rev)}")


def latest(steps: Sequence[Step] = STEPS) -> int:
    """Номер схемы, который знает код: `BASE` плюс число шагов."""
    return BASE + len(steps)


def stamp(con: sqlite3.Connection, steps: Sequence[Step] = STEPS) -> None:
    """Отметки базы, созданной сразу последней схемой (`schema.create`): номер и редакция последнего
    шага — как у базы, которая этот шаг прошла. Транзакция — у вызывающего."""
    _set_user_version(con, latest(steps))
    _set_revision(con, steps[-1].rev if steps else 0)


def _check_table(steps: Sequence[Step]) -> None:
    numbers = [s.number for s in steps]
    if numbers != list(range(BASE + 1, BASE + 1 + len(steps))):
        raise StepTableError(f"таблица шагов схемы не по порядку от {BASE + 1}: {numbers}")


def _tables(con: sqlite3.Connection) -> set[str]:
    return {str(r[0]) for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}


def _check_rev(con: sqlite3.Connection, steps: Sequence[Step], have: int) -> None:
    """База на последнем номере — и редакция последнего шага должна быть та же. Базам ниже
    последнего номера проверять нечего: пройденные ими шаги — прежние, выпущенные, а последний
    они пройдут редакцией кода."""
    if steps and have == latest(steps) and revision(con) != steps[-1].rev:
        raise SchemaRevError(have, revision(con), steps[-1].rev)


def _behind(con: sqlite3.Connection, steps: Sequence[Step]) -> int | None:
    """Сколько шагов базе не хватает до кода; `None` — база пустая (схему создаёт `schema.create`).
    База новее кода, недосозданная, прежней линии, с чужой редакцией — отказы шапки."""
    _check_table(steps)
    have, last = user_version(con), latest(steps)
    if have > last:
        raise SchemaAheadError(have, last)
    names = _tables(con)
    if not names:
        return None                                       # таблиц нет — схему создаёт `schema.create` (с номером)
    if have < BASE:
        if ANCHOR_TABLE in names:
            raise SchemaForeignError()
        raise SchemaPartialError(len(names))
    _check_rev(con, steps, have)
    return last - have


# ── переход ──────────────────────────────────────────────────────────────────

def unbalanced(counts: Counts) -> tuple[str, ...]:
    """Строки «таблица: до N, учтено M (исход k, …)» по несошедшимся счетам."""
    out = []
    for table in sorted(counts):
        tally = counts[table]
        parts = dict(tally.accounted)
        if tally.before < 0 or any(v < 0 for v in parts.values()) or sum(parts.values()) != tally.before:
            detail = ", ".join(f"{k} {v}" for k, v in sorted(parts.items())) or "ничего"
            out.append(f"{table}: до {tally.before}, учтено {sum(parts.values())} ({detail})")
    return tuple(out)


def _fk_off(kernel: Kernel, step: Step) -> None:
    """Выключить внешние ключи на соединении потока — до транзакции шага: внутри транзакции SQLite
    эту прагму молча не исполняет."""
    con = kernel.conn()
    if con.in_transaction:
        raise StepFailedError(step.number, step.title, "шаг без внешних ключей начат внутри транзакции")
    con.execute("PRAGMA foreign_keys = OFF")
    if int(con.execute("PRAGMA foreign_keys").fetchone()[0]) != 0:
        raise StepFailedError(step.number, step.title, "внешние ключи не выключились")


def _fk_on(kernel: Kernel) -> None:
    """Вернуть внешние ключи после транзакции шага, прошёл он или упал. Не вернулись — соединение
    прочь: жить без ключей ему нельзя, каскады удаления молча перестали бы работать, а следующее
    соединение потока откроется с ключами."""
    try:
        con = kernel.conn()
        con.execute("PRAGMA foreign_keys = ON")
        ok = int(con.execute("PRAGMA foreign_keys").fetchone()[0]) == 1
    except sqlite3.Error:
        ok = False
    if not ok:
        log.warning("схема: внешние ключи на соединении не включились после шага — соединение закрыто")
        kernel.close()


def _fk_broken(con: sqlite3.Connection) -> tuple[str, ...]:
    """«таблица (строк N)» по нарушениям внешних ключей во всей базы."""
    seen: dict[str, int] = {}
    for row in con.execute("PRAGMA foreign_key_check"):
        seen[str(row[0])] = seen.get(str(row[0]), 0) + 1
    return tuple(f"{t} (строк {n})" for t, n in sorted(seen.items()))


def _one(kernel: Kernel, step: Step, schema: tuple[str, ...]) -> None:
    if step.fk_off:
        _fk_off(kernel, step)
    try:
        # Замок записи с первой строки, и не только ради «прочитал — записал»: без явного BEGIN
        # правка схемы и номер в заголовке базы шли бы каждая своим коммитом, и упавший посреди
        # шаг оставлял бы базу между номерами.
        with kernel.tx(immediate=True):
            con = kernel.conn()
            if user_version(con) != step.number - 1:
                raise StepFailedError(step.number, step.title, "номер схемы базы изменился под шагом")
            try:
                counts = step.run(con, Ctx(number=step.number, log=log, schema=schema))
            except MigrateError:
                raise
            except Exception as e:                      # noqa: BLE001 — любая причина шага — отказ перехода с её именем
                raise StepFailedError(step.number, step.title, f"{type(e).__name__}: {e}") from e
            if not con.in_transaction:
                raise StepFailedError(step.number, step.title, "шаг закрыл транзакцию сам")
            bad = unbalanced(counts)
            if bad:
                raise StepUnbalancedError(step.number, step.title, bad)
            if step.fk_off:
                broken = _fk_broken(con)
                if broken:
                    raise StepFailedError(step.number, step.title,
                                          "внешние ключи после шага не сходятся — " + ", ".join(broken))
            _set_user_version(con, step.number)
            _set_revision(con, step.rev)
    finally:
        if step.fk_off:
            _fk_on(kernel)


def run(kernel: Kernel, steps: Sequence[Step] = STEPS, *, schema: Sequence[str] = ()) -> int:
    """Довести базу до `latest()` (виды баз — шапка файла); ответ — сколько шагов исполнено. Отказ —
    `errors.MigrateError` и её наследники: база осталась как была, процесс не стартует. Пустая база —
    ноль шагов, схему `run` не создаёт: её создаёт вызывающий (`schema.create(con, schema.collect(defs))`
    в своей транзакции `Kernel.tx(immediate=True)`) — до или после `run`, номер схемы ставит `create`.
    `schema` — операторы свежей схемы шагу, который перестраивает таблицы (`Ctx.schema`)."""
    con = kernel.conn()
    behind = _behind(con, steps)
    if not behind:
        return 0
    have = user_version(con)
    done = 0
    for step in steps[have - BASE:]:
        try:
            _one(kernel, step, tuple(schema))
        except MigrateError as e:
            log.error("схема: %s", e)
            raise
        done += 1
        log.info("схема: шаг %d (%s) пройден, номер схемы %d", step.number, step.title, step.number)
    return done


def require_current(con: sqlite3.Connection, steps: Sequence[Step] = STEPS) -> None:
    """Инструментам терминала: номер базы не последний — `SchemaBehindError` / `SchemaAheadError`;
    база прежней линии — `SchemaForeignError`."""
    behind = _behind(con, steps)
    if behind:
        raise SchemaBehindError(latest(steps) - behind, latest(steps))


__all__ = ["ANCHOR_TABLE", "BASE", "Counts", "Ctx", "STEPS", "Step", "StepFn", "Tally", "latest", "require_current",
           "revision", "run", "stamp", "unbalanced", "user_version"]
