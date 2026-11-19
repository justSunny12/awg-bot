"""Стенд хранилища журнала данных резерва (`journal/store`): сборка над временной базой ядра, игрушечный реестр.

Всё, чего договор (`journal/store/api.py`, `model.py`) не называет, а тестам нужно, собрано здесь — на стыке правится
одно место. Догадки:

1. Сборка — `awgbot.agent.reserve.journal.store.build.build(kernel, registry, counters, keep_dir, *, guest)`, ответ
   исполняет `JournalStore`; импорт — лениво, в `make` (тела может ещё не быть, а тесты обязаны собираться).
2. Таблицы журнала (`jrn_*`) создаёт схема, а не сборка: перечень `TABLES` (описания `kernel.schema.Table`) ищется в
   `awgbot.agent.reserve.journal.store.schema`, затем в `awgbot.agent.reserve.store.schema`; из найденного берутся
   таблицы `jrn_*`. Нигде не найдено — считаем, что таблицы заводит сама сборка. База без таблиц журнала
   (`make(..., journal=False)`) — для признака `absent`.
3. Реестр — аргумент сборки: игрушечный. Записи `jrn_*` и `[state.st_reserve]` берутся из настоящего реестра как есть,
   к ним — по одной таблице на класс данных (`toy_*`) и таблица состояния `st_toy`; таблицы создаются здесь по их
   описанию ниже (у модулей-владельцев настоящих таблиц схем ещё нет). Владелец игрушечных — `agent.toy`.
4. Свежая база — держатель своей эпохи (`holder = self`, роль `holder`); захват по умолчанию может быть выключен —
   `holding` включает его `capture_put(True)` и, если база не держатель, берёт эпоху `pass_(holder="self",
   role="holder")`.
5. «Следующий» — `following`: захват включён, `pass_(holder="peer", role="following")` в транзакции ядра.
6. Каталог сегментов — временный каталог, заведённый заранее; после сборки — `kernel.rehook()` (триггеры соединения
   ставит обращение `on_connect`, ответившее «рано», если схема легла позже).
7. Запись решений тестом — своим SQL в `kernel.tx(owner="toy")`, как модуль-владелец пишет свою таблицу.
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.journal.store.api import Counters, JournalStore
from awgbot.agent.reserve.journal.store.model import JrnEvent, JrnMeta
from awgbot.proto import owners
from tests5.kit import fake, kernel_db

JRN_TABLES = ("jrn_meta", "jrn_events", "jrn_tail", "jrn_counts", "jrn_seen", "jrn_moments")

# по одной таблице на класс данных реестра; номер строки — своя колонка `id`
TOY_REGISTRY = """
[db.toy_dec]
owner = "agent.toy"
jrn = "решение"
backup = "in"
replica = { pkg = "in", merge = "rows" }
id = { column = "id", order = 10 }

[db.toy_mask]
owner = "agent.toy"
jrn = { reasons = "маска", "*" = "решение" }
backup = "in"
replica = { pkg = "in", merge = "rows" }
id = { column = "id", order = 20 }

[db.toy_sec]
owner = "agent.toy"
jrn = { private_key = "секрет", "*" = "решение" }
backup = "in"
replica = { pkg = "in", merge = "rows" }
id = { column = "id", order = 30 }
hidden = ["private_key"]
trim = { private_key = "" }

[db.toy_hist]
owner = "agent.toy"
jrn = "история"
backup = "in"
replica = { pkg = "out", merge = "append" }
id = { column = "id", order = 40 }
history = { at = "archived_at" }

[db.toy_host]
owner = "agent.toy"
jrn = "хост"
backup = "in"
replica = { pkg = "out", merge = "cur" }
id = { column = "id", order = 50 }

[db.toy_cnt]
owner = "agent.toy"
jrn = "счётчик"
backup = "in"
replica = { pkg = "in", merge = "rows" }
id = { column = "id", order = 60 }
counter = "agent.traffic"

[db.toy_loc]
owner = "agent.toy"
jrn = "местное"
backup = "out"
replica = { pkg = "out", merge = "cur" }
id = { column = "id", order = 70 }

[db.toy_rows]
owner = "agent.toy"
jrn = "решение"
backup = "in"
replica = { pkg = "in", merge = "rows" }
rows = { provider = ["telegram"] }
id = { column = "id", order = 80 }

[state.st_toy]
owner = "agent.toy"
keys = ["toy_choice", "toy_mark"]
jrn = { toy_choice = "решение" }
"""

TOY_DDL: tuple[str, ...] = (
    "CREATE TABLE toy_dec (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE toy_mask (id INTEGER PRIMARY KEY, reasons INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE toy_sec (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', private_key TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE toy_hist (id INTEGER PRIMARY KEY, what TEXT NOT NULL DEFAULT '', archived_at TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE toy_host (id INTEGER PRIMARY KEY, label TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE toy_cnt (id INTEGER PRIMARY KEY, rx INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE toy_loc (id INTEGER PRIMARY KEY, v TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE toy_rows (id INTEGER PRIMARY KEY, provider TEXT NOT NULL, subject TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE st_toy (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)",
)

SCHEMA_MODULES = ("awgbot.agent.reserve.journal.store.schema", "awgbot.agent.reserve.store.schema")


def registry() -> owners.Registry:
    """Игрушечный реестр: записи журнала и состояния резерва из настоящего, таблицы `toy_*` и `st_toy`."""
    real = owners.load()
    toy = owners.parse(TOY_REGISTRY)
    mine = tuple(r for r in real.records
                 if (r.kind == "db" and r.name in JRN_TABLES) or (r.kind == "state" and r.name == "st_reserve"))
    state = tuple(k for k in real.state if k.table == "st_reserve") + toy.state
    return owners.Registry(mine + toy.records, state, real.prefixes)


def journal_statements() -> tuple[str, ...]:
    """Операторы создания таблиц `jrn_*` из схемы (догадка 2); не нашлось — пусто."""
    for name in SCHEMA_MODULES:
        try:
            mod = importlib.import_module(name)
        except ModuleNotFoundError:
            continue
        out: list[str] = []
        for table in tuple(getattr(mod, "TABLES", ())):
            if str(getattr(table, "name", "")).startswith("jrn_"):
                out += list(table.statements)
        if out:
            return tuple(out)
    return ()


@dataclass
class Jst:
    """Хранилище над своей базой: ядро, хранилище, подставные счётчики, каталог сегментов."""
    kernel: Kernel
    store: JournalStore
    counters: Any
    keep_dir: Path
    guest: bool

    # ── чтения ────────────────────────────────────────────────────────────
    def meta(self) -> JrnMeta:
        return self.store.meta()

    def rows(self, table: str) -> list[tuple[Any, ...]]:
        return [tuple(r) for r in self.kernel.conn().execute(f"SELECT * FROM {table} ORDER BY id")]

    def events(self, after: int = 0) -> tuple[JrnEvent, ...]:
        return self.store.events_after(after, 4096)

    # ── запись решений своим SQL ─────────────────────────────────────────
    def write(self, sql: str, args: Sequence[Any] = ()) -> None:
        with self.kernel.tx(owner="toy") as cur:
            cur.execute(sql, tuple(args))

    def tx(self) -> Any:
        """Транзакция вызывающего — для смены роли (как у движка: замок записи с первой строки)."""
        return self.kernel.tx(immediate=True, owner="reserve")


def make(tmp_path: Path, name: str = "main", *, guest: bool = False, journal: bool = True) -> Jst:
    """Хранилище над новой базой `<name>.db`, каталог сегментов `<name>-jrn/`."""
    from awgbot.agent.reserve.journal.store import build as store_build   # тела может ещё не быть

    kernel = kernel_db(tmp_path / f"{name}.db")
    with kernel.tx(immediate=True) as cur:
        for statement in TOY_DDL + (journal_statements() if journal else ()):
            cur.execute(statement)
    keep = tmp_path / f"{name}-jrn"
    keep.mkdir()
    counters = fake(Counters, "traffic")
    store = store_build.build(kernel, registry(), counters, str(keep), guest=guest)
    kernel.rehook()
    return Jst(kernel=kernel, store=store, counters=counters, keep_dir=keep, guest=guest)


def holding(j: Jst) -> Jst:
    """База — держатель эпохи с включённым захватом (догадка 4)."""
    j.store.capture_put(True)
    m = j.meta()
    if m.holder != "self" or m.role != "holder":
        with j.tx() as cur:
            j.store.pass_(cur, holder="self", role="holder", why="test")
    m = j.meta()
    assert (m.holder, m.role, m.capture) == ("self", "holder", True), f"подготовка: не держатель — {m}"
    return j


def following(j: Jst, *, fork: int | None = None, keep_own: bool = False) -> Jst:
    """База — следующий за держателем второй стороны (догадка 5)."""
    holding(j)
    with j.tx() as cur:
        j.store.pass_(cur, holder="peer", role="following", why="test", fork=fork, keep_own=keep_own)
    m = j.meta()
    assert (m.holder, m.role) == ("peer", "following"), f"подготовка: не следующий — {m}"
    return j


def sync_level(kernel: Kernel) -> int:
    """`PRAGMA synchronous` соединения потока: 1 — NORMAL, 2 — FULL."""
    return int(kernel.conn().execute("PRAGMA synchronous").fetchone()[0])


__all__ = ["JRN_TABLES", "Jst", "TOY_DDL", "TOY_REGISTRY", "following", "holding", "journal_statements", "make",
           "registry", "sync_level"]
