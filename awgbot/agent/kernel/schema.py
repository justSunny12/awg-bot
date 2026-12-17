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

Создание идёт по одному оператору и без `executescript`: тот коммитит перед собой, а номер схемы
обязан лечь той же транзакцией, что и таблицы.
"""
from __future__ import annotations

import re
import secrets
import sqlite3
from dataclasses import dataclass
from typing import Final, Sequence

from awgbot.proto import owners

from . import migrate
from .clock import Clock
from .db import Kernel
from .wiring import AssemblyError, ModuleDef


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


# ── службы ядра ──────────────────────────────────────────────────────────────

_ACTION_LOG: Final = Table("action_log", ("""
CREATE TABLE action_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         TEXT NOT NULL,
    actor      TEXT NOT NULL,                    -- telegram:123 | cli:root; system:* не пишется
    op         TEXT NOT NULL,                    -- devices.add
    target     TEXT NOT NULL DEFAULT '',         -- profile:12 | device:40
    outcome    TEXT NOT NULL,                    -- ok | <код ошибки>
    req        TEXT NOT NULL DEFAULT ''          -- id запроса кадра
)""", """
CREATE INDEX action_log_at    ON action_log(at)""", """
CREATE INDEX action_log_actor ON action_log(actor, at)"""))

# Ключ — пара «область, ключ»: область — класс вызывающего (один класс не вытесняет исходы
# другого), ключ — «актор|ключ вызывающего». Запись «исполняется» исхода не имеет, завершённая —
# имеет: одно без другого не бывает (CHECK). `boot` — метка процесса, занявшего ключ: по ней
# «исполняется» своего процесса отличается от оставшейся после прежнего. Время — секунды эпохи по
# часам хоста: срок обязан пережить перезапуск, а сравнивать его приходится в каждом вызове.
_KERNEL_IDEM: Final = Table("kernel_idem", ("""
CREATE TABLE kernel_idem (
    scope      TEXT    NOT NULL,                 -- класс вызывающего: bot | cli | open
    key        TEXT    NOT NULL,                 -- актор|ключ вызывающего
    print      TEXT    NOT NULL,                 -- отпечаток запроса: sha256 метода и аргументов
    state      TEXT    NOT NULL CHECK (state IN ('run', 'done')),
    boot       TEXT    NOT NULL,                 -- метка процесса, занявшего ключ
    outcome    TEXT,                             -- JSON исхода: {"result": …} | {"error": [код, данные]}
    at         INTEGER NOT NULL,                 -- когда ключ занят
    expires    INTEGER NOT NULL,                 -- с этого момента записи нет
    PRIMARY KEY (scope, key),
    CHECK ((state = 'run') = (outcome IS NULL))
) WITHOUT ROWID""", """
CREATE INDEX kernel_idem_expires ON kernel_idem(expires)"""))

# Очередь событий: строка на адресата, ждёт подтверждения подписчика или срока жизни. Моменты — в
# поясе хранения, сравниваются строками. Подтверждённые и снятые строки живут срок хранения: по ним
# команда терминала показывает последние события. Строка с долгом действия (owed) срок хранения переживает,
# пока такт писем действие не исполнит. Строка источника (src — слот шлюза, чьё событие принял сервер) несёт
# ключ повтора источника (src_key: тот же ключ второй строки не даёт) и момент приёма (got): `at` у неё —
# момент события по возрасту, который назвал источник.
_EV_OUTBOX: Final = Table("ev_outbox", ("""
CREATE TABLE ev_outbox (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    eid        INTEGER NOT NULL,                 -- событие: seq его первой строки (строка — на адресата)
    at         TEXT    NOT NULL,                 -- момент выпуска
    kind       TEXT    NOT NULL,
    variant    TEXT    NOT NULL DEFAULT '',
    role       TEXT    NOT NULL,                 -- роль адресата
    pid        INTEGER NOT NULL DEFAULT 0,       -- участник; 0 — держатели роли на момент доставки
    urgency    TEXT    NOT NULL,                 -- critical | normal | silent — как решено при выпуске
    fields     TEXT    NOT NULL,                 -- JSON по схеме каталога, без секретов
    actions    TEXT    NOT NULL DEFAULT '[]',    -- JSON: кнопки, которые место выпуска оставило из допустимых
    thread     TEXT    NOT NULL DEFAULT '',      -- ключ нити замещения
    dedup      TEXT    NOT NULL DEFAULT '',      -- ключ «один раз»
    live       TEXT    NOT NULL DEFAULT '',      -- ключ обновляемого сообщения; пусто — новым сообщением
    live_end   INTEGER NOT NULL DEFAULT 0 CHECK (live_end IN (0, 1)),   -- событие закрывает своё сообщение
    until      TEXT    NOT NULL DEFAULT '',      -- срок жизни; пусто — не протухает
    state      TEXT    NOT NULL DEFAULT 'new' CHECK (state IN ('new', 'acked', 'failed', 'expired', 'replaced')),
    acked_by   TEXT    NOT NULL DEFAULT '',      -- подписчик, чей исход записан
    acked_at   TEXT    NOT NULL DEFAULT '',
    mailed     TEXT    NOT NULL DEFAULT '',      -- момент письма по событию
    flaw       TEXT    NOT NULL DEFAULT '',      -- чем событие не сошлось с каталогом
    owed       INTEGER NOT NULL DEFAULT 0 CHECK (owed IN (0, 1)),  -- действие владельца по исходу не исполнено
    src        INTEGER NOT NULL DEFAULT 0 CHECK (src >= 0),        -- источник: слот шлюза; 0 — событие этой установки
    src_key    TEXT    NOT NULL DEFAULT '',      -- ключ повтора источника; у своих пусто
    got        TEXT    NOT NULL DEFAULT '',      -- момент приёма строки источника; у своих пусто
    CHECK ((src = 0) = (src_key = '') AND (src = 0) = (got = ''))
)""", """
CREATE INDEX ev_outbox_state ON ev_outbox(state, seq)""", """
CREATE INDEX ev_outbox_dedup ON ev_outbox(kind, dedup) WHERE dedup != ''""", """
CREATE INDEX ev_outbox_owed ON ev_outbox(seq) WHERE owed = 1""", """
CREATE UNIQUE INDEX ev_outbox_src ON ev_outbox(src, src_key) WHERE src != 0"""))

SERVICES: Final[tuple[Table, ...]] = (_ACTION_LOG, _KERNEL_IDEM, _EV_OUTBOX)

# Таблица состояния: значение — строка, как её пишет владелец (пустая — тоже значение);
# `updated_at` ставит шов состояния при каждой записи.
_STATE: Final = """
CREATE TABLE {name} (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
)"""


def _state_tables() -> tuple[Table, ...]:
    return tuple(Table(rec.name, (_STATE.format(name=rec.name),)) for rec in owners.load().of_kind("state"))


# ── сбор ─────────────────────────────────────────────────────────────────────

def collect(defs: Sequence[ModuleDef]) -> tuple[Table, ...]:
    """Таблицы модулей роли в порядке слоёв (`<модуль>.store.schema.TABLES`), затем службы ядра,
    затем таблицы состояния по записям `state` реестра. Имя занято дважды или таблицы нет в
    реестре — `wiring.AssemblyError`."""
    reg = owners.load()
    out: list[Table] = []
    seen: dict[str, str] = {}
    for d in defs:
        for table in tuple(getattr(d.schema, "TABLES", ())) if d.schema is not None else ():
            if not isinstance(table, Table):
                raise AssemblyError(f"{d.name}: TABLES — описания schema.Table")
            if reg.db(table.name) is None:
                raise AssemblyError(f"{d.name}: таблицы {table.name} нет в реестре владения")
            if table.name in seen:
                raise AssemblyError(f"таблица {table.name} описана дважды: {seen[table.name]} и {d.name}")
            seen[table.name] = d.name
            out.append(table)
    for table in SERVICES + _state_tables():
        if table.name in seen:
            raise AssemblyError(f"таблица {table.name} — ядра, а описана у {seen[table.name]}")
        seen[table.name] = "kernel"
        out.append(table)
    return tuple(out)


def histories(defs: Sequence[ModuleDef]) -> tuple[History, ...]:
    """Таблицы истории модулей роли — такту `kernel.history_purge`."""
    out: list[History] = []
    for d in defs:
        for one in tuple(getattr(d.schema, "HISTORIES", ())) if d.schema is not None else ():
            if not isinstance(one, History):
                raise AssemblyError(f"{d.name}: HISTORIES — описания schema.History")
            out.append(one)
    return tuple(out)


# ── создание ─────────────────────────────────────────────────────────────────

_NAME: Final = re.compile(r"\s*CREATE\s+(?:UNIQUE\s+)?(?:TABLE|INDEX|TRIGGER|VIEW)\s+([a-z][a-z0-9_]*)")


def name_of(statement: str) -> str:
    """Имя таблицы или индекса, которые создаёт оператор."""
    found = _NAME.match(statement)
    if found is None:
        raise ValueError(f"не оператор создания: {statement[:40]!r}")
    return found.group(1)


def create(con: sqlite3.Connection, tables: Sequence[Table]) -> None:
    """Свежая база: по одному оператору, затем номер схемы — последний (`migrate.latest()`:
    `BASE` плюс число шагов 5.x) и линия базы той же транзакцией. Зовут: старт службы на пустой базе и
    программа переноса на базе, которую она строит рядом.

    Линия базы (`db_line` состояния ядра) — случайная метка, которую база получает один раз, при создании, и
    уносит с собой в копию: по ней восстановление отличает «тот же сервер или его продолжение» от нового
    сервера и чужой копии. Программа переноса после создания кладёт поверх линию прежней базы."""
    began = not con.in_transaction
    if began:
        con.execute("BEGIN IMMEDIATE")
    try:
        for table in tables:
            for statement in table.statements:
                con.execute(statement.strip())
        migrate.stamp(con)
        _line(con)
    except BaseException:
        if began and con.in_transaction:
            con.rollback()
        raise
    if began:
        con.commit()


DB_LINE: Final = "db_line"


def _line(con: sqlite3.Connection) -> None:
    """Линия свежей базы: пишется, если таблица состояния ядра создана и линии ещё нет."""
    from . import state                                  # состояние ядра знает свои таблицы; схема — ниже него
    if not _has_table(con, state.FALLBACK):
        return
    if not state.get(con, DB_LINE):
        state.put(con, DB_LINE, secrets.token_hex(8))


def _has_table(con: sqlite3.Connection, name: str) -> bool:
    return con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def ensure(con: sqlite3.Connection, tables: Sequence[Table]) -> tuple[str, ...]:
    """Чего нет — досоздать; ответ — имена досозданных таблиц и индексов по порядку операторов
    (таблица, снятая вместе со своими индексами, досоздаётся с ними). Транзакция — у вызывающего.
    По одному оператору и по имени, а не `IF NOT EXISTS` в тексте: текст DDL остаётся тем, что
    попадёт в `sqlite_master` и в снимок схемы, без служебных слов."""
    have = {str(r[0]) for r in con.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index')")}
    made: list[str] = []
    for table in tables:
        for statement in table.statements:
            name = name_of(statement)
            if name not in have:
                con.execute(statement.strip())
                have.add(name)
                made.append(name)
    return tuple(made)


# ── уборка историй ───────────────────────────────────────────────────────────

PURGE_BATCH: Final = 500                 # строк истории за пачку: замок записи не держится на всю уборку


def purge_histories(kernel: Kernel, tables: Sequence[History], years: int, *, clock: Clock | None = None,
                    batch: int = PURGE_BATCH) -> dict[str, int]:
    """Строки историй старше `years` лет (по календарю: високосные — честно) — прочь, пачками, каждая
    пачка — своей транзакцией. Ответ — {таблица: убрано}. Зовёт такт ядра `kernel.history_purge`; срок
    меньше года не применяется (ошибка в настройке не должна стирать историю)."""
    if years < 1:
        return {}
    now = clock if clock is not None else Clock()
    at = now.now()
    try:
        back = at.replace(year=at.year - int(years))
    except ValueError:                                  # 29 февраля в невисокосный год — 28-е
        back = at.replace(year=at.year - int(years), day=28)
    cutoff = str(now.moment(back))
    removed: dict[str, int] = {}
    size = max(1, int(batch))
    for one in tables:
        if re.fullmatch(r"[a-z][a-z0-9_]*", one.table) is None or re.fullmatch(r"[a-z][a-z0-9_]*", one.at) is None:
            raise ValueError(f"история {one.table!r}: имя не по форме")
        total = 0
        while True:
            with kernel.tx() as cur:
                n = 0
                # сначала чтение: оператор записи открыл бы транзакцию и коммит, даже не найдя строк, —
                # и каждую ночь будил бы такты, ждущие записи «неизвестно кого»
                if cur.execute(f"SELECT 1 FROM {one.table} WHERE {one.at} < ? LIMIT 1", (cutoff,)).fetchone():
                    cur.execute(f"DELETE FROM {one.table} WHERE rowid IN (SELECT rowid FROM {one.table} "
                                f"WHERE {one.at} < ? LIMIT ?)", (cutoff, size))
                    n = int(cur.rowcount)
            total += n
            if n < size:
                break
        if total:
            removed[one.table] = total
    return removed


__all__ = ["History", "PURGE_BATCH", "SERVICES", "Table", "collect", "create", "ensure", "histories", "name_of",
           "purge_histories"]
