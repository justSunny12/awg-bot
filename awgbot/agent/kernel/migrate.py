"""migrate.py — номер схемы базы и односторонние шаги.

Номер схемы — счётчик шагов в `PRAGMA user_version`: у базы, которую шаги ещё
не трогали, он 0. Номер — не номер выпуска: связь «шаг → выпуск» — таблица
`STEPS`. Шаг, вошедший в выпущенную сборку, больше не правится: следующая
правка схемы — новый шаг, иначе хост на той сборке на следующую не перейдёт.

Где зовётся `run`. Только на старте службы — входы сервера, шлюза и
сопряжения шлюза, до первого обращения к данным и до `init_schema`. Четвёртый
вход службы, гостевой экземпляр, шагов не исполняет: его база — реплика,
собранная вторым сервером, и схема старше кода значит, что серверы на разных
выпусках, — отказ. Инструменты терминала шаги над рабочей базой тоже не
исполняют: шаг односторонний, а снимок данных для отката берёт обновление
службы — инструмент, заставший базу с прежним номером (`require_current`),
отказывает словами «сначала запусти сервис». Единственный вызов вне старта
службы — перевод резервной копии прежней схемы (`agent/backups/legacy42`):
над базой распакованной копии во временном каталоге, рабочая база не тронута.

Три вида базы на входе:
- пустая (таблиц нет) — не переход: схему целиком создаёт `init_schema`, она
  всегда последняя, поэтому номер ставится сразу последний;
- без таблицы `clients`, но с другими — первый старт оборвался посреди
  создания; достраивать вслепую нельзя (неизвестно, какой код начал) — отказ;
- живая — шаги старше её номера, по одному.

База с номером больше числа шагов кода — отказ: её оставил более новый код.

Редакция шага. Пока шаг не вошёл в выпущенную сборку, его дописывают, и база,
которую переделала сборка с прежней редакцией, новой редакции уже не получит:
шаг исполняется целиком и один раз. Чтобы такая база не сошла за готовую,
рядом с номером схемы лежит редакция последнего пройденного шага (`PRAGMA
application_id` — второе число заголовка базы, пишется той же транзакцией):
номер последний, а редакция не та, что у кода, — отказ `SchemaRevError`.
С выпуском шаг замерзает вместе с редакцией, и сторож молчит.

Шаг без внешних ключей (`Step.fk_off`). Перестройка таблицы-родителя (новая
таблица, перенос строк, удаление прежней, переименование) при включённых ключах
каскадом стёрла бы строки детей, а внутри транзакции SQLite ключи не
переключает. Такой шаг идёт так: ключи выключаются на соединении ДО транзакции,
перед коммитом — `PRAGMA foreign_key_check` (нарушение — провал шага с именами
таблиц, база как была), после транзакции ключи включаются обратно; соединение,
на котором они не включились, закрывается — следующее откроется с ними.
"""
from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field
from typing import Callable, Final, Literal, Mapping, Sequence

from .db import Kernel
from .errors import (MigrateError, SchemaAheadError, SchemaBehindError, SchemaPartialError, SchemaRevError,
                     StepFailedError, StepTableError, StepUnbalancedError)

log = logging.getLogger("awgbot.kernel")

ANCHOR_TABLE: Final = "clients"                       # есть она — схема создана, а не начата


@dataclass(frozen=True)
class Tally:
    """Счёт шага по одной таблице: сколько строк было до шага и куда делась
    каждая (`accounted`: имя исхода → число; имена даёт шаг — «разложено»,
    «снято», «в след интерфейса»). Сходится, когда сумма исходов равна `before`."""

    before: int
    accounted: Mapping[str, int] = field(default_factory=dict)


Counts = Mapping[str, Tally]                            # таблица → её счёт


@dataclass(frozen=True)
class Ctx:
    """Что шаг получает кроме соединения."""

    number: int
    log: logging.Logger
    admin_id: int = 0                                   # администратор установки по её окружению; 0 — не назван
    schema: tuple[str, ...] = ()                        # операторы свежей схемы — шагу, который перестраивает таблицы


# Шаг работает на соединении открытой транзакции и сам её не закрывает: ни
# `commit`, ни `executescript` (тот коммитит перед собой). Столбцы — только по
# именам: порядок столбцов у баз разных хостов разный.
StepFn = Callable[[sqlite3.Connection, Ctx], Counts]


@dataclass(frozen=True)
class Step:
    number: int
    since: str                                          # выпуск, с которым шаг пришёл
    title: str
    run: StepFn
    fk_off: bool = False                                # шаг перестраивает таблицы-родители: без внешних ключей
    rev: int = 0                                        # редакция шага до выпуска; с выпуском замерзает


# Шаги — модулями `steps/sNNN.py`; номера подряд от единицы. Импорт здесь, а не
# в шапке: модулю шага нужны типы, объявленные выше.
from .steps import s001 as _s001  # noqa: E402
from .steps import s002 as _s002  # noqa: E402
from .steps import s003 as _s003  # noqa: E402

STEPS: Final[tuple[Step, ...]] = (
    Step(1, "5.0.0", _s001.TITLE, _s001.run, fk_off=True, rev=2),
    Step(2, "5.0.0", _s002.TITLE, _s002.run, rev=1),
    Step(3, "5.0.0", _s003.TITLE, _s003.run, rev=1),
)


@dataclass(frozen=True)
class StepDone:
    number: int
    title: str
    counts: Counts


@dataclass(frozen=True)
class Report:
    """Итог `run`: номер до и после, пройденные шаги; `fresh` — база была пустой."""

    before: int
    after: int
    fresh: bool
    steps: tuple[StepDone, ...] = ()


# ── номер и вид базы ─────────────────────────────────────────────────────────

def user_version(con: sqlite3.Connection) -> int:
    return int(con.execute("PRAGMA user_version").fetchone()[0])


def set_user_version(con: sqlite3.Connection, number: int) -> None:
    """Номер пишется в заголовок базы той же транзакцией, что и данные шага:
    откат шага возвращает и номер. PRAGMA не принимает подстановок — число
    вписывается в текст, поэтому только `int`."""
    con.execute(f"PRAGMA user_version = {int(number)}")


def revision(con: sqlite3.Connection) -> int:
    return int(con.execute("PRAGMA application_id").fetchone()[0])


def set_revision(con: sqlite3.Connection, rev: int) -> None:
    """Редакция последнего пройденного шага — в заголовок базы, той же
    транзакцией, что номер схемы и данные шага."""
    con.execute(f"PRAGMA application_id = {int(rev)}")


def stamp(con: sqlite3.Connection, steps: Sequence[Step] = STEPS) -> None:
    """Отметки базы, созданной сразу последней схемой: номер и редакция
    последнего шага — как у базы, которая этот шаг прошла."""
    set_user_version(con, len(steps))
    set_revision(con, steps[-1].rev if steps else 0)


def _check_rev(con: sqlite3.Connection, steps: Sequence[Step], have: int) -> None:
    """База на последнем номере — и редакция последнего шага должна быть та же.
    Базам ниже последнего номера проверять нечего: пройденные ими шаги — прежние,
    выпущенные, а последний они пройдут редакцией кода."""
    if steps and have == len(steps) and revision(con) != steps[-1].rev:
        raise SchemaRevError(have, revision(con), steps[-1].rev)


def shape(con: sqlite3.Connection) -> Literal["empty", "partial", "live"]:
    names = {str(r[0]) for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}
    if not names:
        return "empty"
    return "live" if ANCHOR_TABLE in names else "partial"


def check_table(steps: Sequence[Step]) -> None:
    numbers = [s.number for s in steps]
    if numbers != list(range(1, len(steps) + 1)):
        raise StepTableError(f"таблица шагов схемы не по порядку: {numbers}")


def pending(con: sqlite3.Connection, steps: Sequence[Step] = STEPS) -> int:
    """Сколько шагов базе не хватает до кода — для тех, кто шаги не исполняет
    (инструменты терминала): больше нуля — «сначала запусти сервис». Пустая
    база не ждёт ничего; база новее кода и недосозданная — те же отказы, что
    у `run`."""
    check_table(steps)
    have, last = user_version(con), len(steps)
    if have > last:
        raise SchemaAheadError(have, last)
    kind = shape(con)
    if kind == "partial":
        raise SchemaPartialError(_tables(con))
    if kind == "empty":
        return 0
    _check_rev(con, steps, have)
    return last - have


def require_current(con: sqlite3.Connection, steps: Sequence[Step] = STEPS) -> None:
    """Для входов, которые шаги не исполняют: база на схеме кода — иначе отказ
    (старше — `SchemaBehindError`, новее и недосозданная — как у `run`)."""
    behind = pending(con, steps)
    if behind:
        raise SchemaBehindError(len(steps) - behind, len(steps))


def _tables(con: sqlite3.Connection) -> int:
    return int(con.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchone()[0])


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
    """Выключить внешние ключи на соединении потока — до транзакции шага: внутри
    транзакции SQLite эту прагму молча не исполняет."""
    con = kernel.conn()
    if con.in_transaction:
        raise StepFailedError(step.number, step.title, "шаг без внешних ключей начат внутри транзакции")
    con.execute("PRAGMA foreign_keys = OFF")
    if int(con.execute("PRAGMA foreign_keys").fetchone()[0]) != 0:
        raise StepFailedError(step.number, step.title, "внешние ключи не выключились")


def _fk_on(kernel: Kernel) -> None:
    """Вернуть внешние ключи после транзакции шага, прошёл он или упал. Не
    вернулись (транзакция не закрылась, соединение сломано) — соединение прочь:
    жить без ключей ему нельзя, каскады удаления молча перестали бы работать, а
    следующее соединение потока откроется с ключами."""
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
    """«таблица (строк N)» по нарушениям внешних ключей во всей базе."""
    seen: dict[str, int] = {}
    for row in con.execute("PRAGMA foreign_key_check"):
        seen[str(row[0])] = seen.get(str(row[0]), 0) + 1
    return tuple(f"{t} (строк {n})" for t, n in sorted(seen.items()))


def _one(kernel: Kernel, step: Step, admin_id: int = 0, schema: tuple[str, ...] = ()) -> StepDone:
    if step.fk_off:
        _fk_off(kernel, step)
    try:
        # Замок записи с первой строки, и не только ради «прочитал — записал»: без явного
        # BEGIN правка схемы и номер в заголовке базы шли бы каждая своим коммитом, и
        # упавший посреди шаг оставлял бы базу между номерами.
        with kernel.tx(immediate=True):
            con = kernel.conn()
            if user_version(con) != step.number - 1:
                raise StepFailedError(step.number, step.title, "номер схемы базы изменился под шагом")
            try:
                counts = step.run(con, Ctx(number=step.number, log=log, admin_id=admin_id, schema=schema))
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
            set_user_version(con, step.number)
            set_revision(con, step.rev)
    finally:
        if step.fk_off:
            _fk_on(kernel)
    return StepDone(number=step.number, title=step.title, counts=dict(counts))


def run(kernel: Kernel, *, steps: Sequence[Step] = STEPS, admin_id: int = 0,
        schema: Sequence[str] = ()) -> Report:
    """Довести базу до схемы кода. Каждый шаг — одна транзакция вместе с
    подъёмом номера и сверкой счётчиков до коммита; провал — откат шага и
    исключение `MigrateError` (кодовое слово причины — `why`), пройденные до
    него шаги остаются. Повторный запуск на базе с последним номером ничего
    не делает. `admin_id` — администратор установки по её окружению, `schema` —
    операторы свежей схемы: их получают шаги через `Ctx`."""
    check_table(steps)
    con = kernel.conn()
    have, last = user_version(con), len(steps)
    if have > last:
        raise SchemaAheadError(have, last)
    kind = shape(con)
    if kind == "partial":
        raise SchemaPartialError(_tables(con))
    if kind == "empty":
        if have != last or (steps and revision(con) != steps[-1].rev):
            with kernel.tx(immediate=True):
                stamp(kernel.conn(), steps)
        return Report(before=have, after=last, fresh=True)
    _check_rev(con, steps, have)
    done = []
    for step in steps[have:]:
        try:
            done.append(_one(kernel, step, int(admin_id or 0), tuple(schema)))
        except MigrateError as e:
            log.error("схема: %s", e)
            raise
        log.info("схема: шаг %d (%s) пройден, номер схемы %d", step.number, step.title, step.number)
    return Report(before=have, after=last, fresh=False, steps=tuple(done))
