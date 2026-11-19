"""Стенд второй половины хранилища журнала: пара баз «держатель — следующий», таблицы со ссылками и
уникальностью, пересборка над той же базой, снимок и хранилища процесса открытия.

Дополняет `_make.py` (его не меняет); всё, чего договор (`journal/store/api.py`, `model.py`, `build.py`) не
называет, а тестам нужно, — здесь, в одном месте:

1. Реестр второй половины — игрушечный реестр `_make.registry()` плюс таблицы `toy_par` (родитель; ради
   единственного ребёнка `toy_kid` хвост его заводит — `sole_child`), `toy_kid` (ссылка `par_id → toy_par`,
   `ON DELETE CASCADE`; уникальность `code`), `toy_wide` (у следующего бывает без колонки `extra`), `toy_extra`
   (у следующего бывает без таблицы) — класс «решение»; `toy_mkey` — маска без своего номера строки (ключ — номер
   строки-владельца, как у масок блокировок): вставка по существующему ключу — правка; `toy_gw` — данные хоста,
   которые в хвост не идут (`tail = false`, как у таблицы шлюзов); `devices` — таблица устройств с открытым ключом
   `public_key` и закрытым-секретом: отложенные закрытые ключи хвоста хранилище узнаёт по имени таблицы устройств
   и колонке открытого ключа (`build.py`), а не по полю реестра.
2. Пара (`pair`): держатель поднимает эпоху `lift` до `EPOCH`, следующий уходит в следование с точкой 0 и
   номером эпохи держателя (`follow_epoch`) — события держателя ложатся у следующего с первого номера.
3. Пересборка (`rebuild`) — новое ядро над тем же файлом и новая сборка; прежнее ядро закрыто.
4. Момент события (`stamp_at`) — правкой колонки `at` строки `jrn_events` (таблица описана в `schema.py`): момент
   события пишет SQL триггера захвата, шва часов у хранилища нет, а иначе нельзя положить в хвост события по обе
   стороны границы `cut` и «не сравнить», не ожидая по часам. Единственное допущенное место, где тест пишет таблицу
   хранилища; других прямых записей в таблицы хранилища стенд и тесты не делают.
5. Снимок для процесса открытия (`snapshot`) — согласованная копия базы основы (`Kernel.copy_to`) без строк
   таблиц журнала (журнал местный у каждой базы, в копию не идёт); отметки `SnapMarks` — линия, эпоха и последний
   номер основы, `cs`/`cb` — названные тестом.
6. Хранилище резерва для процесса открытия — каталог сегментов второй стороны отдельной сборки (`make2(...,
   "rsv")`, `segments()` без аргумента — без правила эпох); события и пачки основы туда кладёт `ship` запечаткой
   `records()` под `K`. Процесс открытия (`open_guest`) — как его собирает `take/proc`: хранилище с `guest=True`
   над файлом базы гостя (каталог сегментов — журнал гостя `guest_dir`) со своими подставными счётчиками
   (`counts` — их ответы, по умолчанию «сложено»), вход — `opener()` этой сборки, `keep_dir` — каталог хранилища
   резерва; после открытия ядро процесса закрывается.
7. База гостя после открытия читается сборкой над её файлом с `guest=True` (`over`), каталог её журнала —
   `guest_dir` открытия.
8. Месяц счётчиков получателя (`reset_month`) — ключ `last_monthly_reset` владельца счётчиков, записанный его
   транзакцией (`owner="traffic"`), как его кладёт месячный сброс.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Sequence

from awgbot.agent.kernel import schema as kschema
from awgbot.agent.kernel import state as kstate
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.journal.store.api import Counters
from awgbot.agent.reserve.journal.store.model import JrnEvent, Opened, SnapMarks
from awgbot.agent.reserve.journal.store.schema import TABLES
from awgbot.agent.traffic.model import DeltasApplied
from awgbot.proto import owners
from awgbot.proto.types import Moment
from tests5.kit import fake, kernel_db

from ._make import JRN_TABLES, TOY_DDL, TOY_REGISTRY, Jst, following, holding

K = b"\xab" * 32                                         # ключ записей журнала пары — заглушка
K_OTHER = b"\xcd" * 32
EPOCH = 5                                                # эпоха держателя в паре

TOY2_REGISTRY = TOY_REGISTRY + """
[db.toy_par]
owner = "agent.toy"
jrn = "решение"
backup = "in"
replica = { pkg = "in", merge = "rows" }
id = { column = "id", order = 90 }
sole_child = "toy_kid"

[db.toy_kid]
owner = "agent.toy"
jrn = "решение"
backup = "in"
replica = { pkg = "in", merge = "rows" }
id = { column = "id", order = 100 }
refs = { par_id = "toy_par" }
unique = [["code"]]

[db.toy_wide]
owner = "agent.toy"
jrn = "решение"
backup = "in"
replica = { pkg = "in", merge = "rows" }
id = { column = "id", order = 110 }

[db.toy_extra]
owner = "agent.toy"
jrn = "решение"
backup = "in"
replica = { pkg = "in", merge = "rows" }
id = { column = "id", order = 120 }

[db.toy_mkey]
owner = "agent.toy"
jrn = { reasons = "маска", "*" = "решение" }
backup = "in"
replica = { pkg = "in", merge = "rows" }

[db.toy_gw]
owner = "agent.toy"
jrn = "хост"
backup = "in"
replica = { pkg = "out", merge = "cur" }
tail = false

[db.devices]
owner = "agent.toy"
jrn = { private_key = "секрет", "*" = "решение" }
backup = "in"
replica = { pkg = "in", merge = "rows" }
id = { column = "id", order = 5 }
hidden = ["public_key", "private_key"]
"""

DDL2: dict[str, str] = {
    "toy_par": "CREATE TABLE toy_par (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '')",
    "toy_kid": ("CREATE TABLE toy_kid (id INTEGER PRIMARY KEY, "
                "par_id INTEGER NOT NULL REFERENCES toy_par(id) ON DELETE CASCADE, code TEXT UNIQUE)"),
    "toy_wide": "CREATE TABLE toy_wide (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', extra TEXT)",
    "toy_extra": "CREATE TABLE toy_extra (id INTEGER PRIMARY KEY, v TEXT NOT NULL DEFAULT '')",
    "toy_mkey": "CREATE TABLE toy_mkey (owner INTEGER PRIMARY KEY, reasons INTEGER NOT NULL DEFAULT 0)",
    "toy_gw": "CREATE TABLE toy_gw (slot INTEGER PRIMARY KEY, label TEXT NOT NULL DEFAULT '')",
    "devices": ("CREATE TABLE devices (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', "
                "public_key TEXT NOT NULL DEFAULT '', private_key TEXT NOT NULL DEFAULT '')"),
}
NARROW_WIDE = "CREATE TABLE toy_wide (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '')"


def registry2() -> owners.Registry:
    """Игрушечный реестр `_make` и таблицы второй половины (п. 1)."""
    real = owners.load()
    toy = owners.parse(TOY2_REGISTRY)
    mine = tuple(r for r in real.records
                 if (r.kind == "db" and r.name in JRN_TABLES) or (r.kind == "state" and r.name == "st_reserve"))
    state = tuple(k for k in real.state if k.table == "st_reserve") + toy.state
    return owners.Registry(mine + toy.records, state, real.prefixes)


def _build(kernel: Kernel, keep: Path, guest: bool) -> Jst:
    from awgbot.agent.reserve.journal.store import build as store_build

    counters = fake(Counters, "traffic")
    store = store_build.build(kernel, registry2(), counters, str(keep), guest=guest)
    kernel.rehook()
    return Jst(kernel=kernel, store=store, counters=counters, keep_dir=keep, guest=guest)


def make2(tmp_path: Path, name: str = "main", *, guest: bool = False, skip: Sequence[str] = (),
          narrow: bool = False, keep: Path | None = None) -> Jst:
    """Хранилище над новой базой `<name>.db` с таблицами второй половины; `skip` — каких таблиц п. 1 у этой базы
    нет; `narrow` — `toy_wide` без колонки `extra`; `keep` — каталог сегментов (по умолчанию `<name>-jrn/`)."""
    kernel = kernel_db(tmp_path / f"{name}.db")
    with kernel.tx(immediate=True) as cur:
        for statement in TOY_DDL:
            cur.execute(statement)
        for table, statement in DDL2.items():
            if table in skip:
                continue
            cur.execute(NARROW_WIDE if (narrow and table == "toy_wide") else statement)
        kschema.ensure(kernel.conn(), TABLES)
    keep = keep if keep is not None else tmp_path / f"{name}-jrn"
    keep.mkdir(exist_ok=True)
    return _build(kernel, keep, guest)


def over(path: Path, keep: Path, *, guest: bool) -> Jst:
    """Хранилище над уже существующим файлом базы (п. 3, п. 7)."""
    keep.mkdir(exist_ok=True)
    return _build(Kernel(path), keep, guest)


def rebuild(j: Jst) -> Jst:
    """Пересборка над той же базой и тем же каталогом (п. 3)."""
    path = Path(j.kernel.path)
    j.kernel.close()
    return over(path, j.keep_dir, guest=j.guest)


def pair(holder: Jst, follower: Jst) -> tuple[Jst, Jst]:
    """Держатель эпохи `EPOCH` и следующий за ним с точкой 0 (п. 2)."""
    holding(holder)
    with holder.tx() as cur:
        holder.store.lift(cur, EPOCH, why="test")
    following(follower, fork=0)
    with follower.tx() as cur:
        follower.store.follow_epoch(cur, holder.meta().epoch)
    hm, fm = holder.meta(), follower.meta()
    assert (hm.holder, hm.role, hm.epoch) == ("self", "holder", EPOCH), f"подготовка: держатель — {hm}"
    assert (fm.holder, fm.role, fm.epoch, fm.applied) == ("peer", "following", EPOCH, 0), f"подготовка: следующий — {fm}"
    return holder, follower


def stamp_at(j: Jst, i: int, at: str) -> None:
    """Момент решения события `i` журнала (п. 4)."""
    with j.kernel.tx(owner="reserve") as cur:
        cur.execute("UPDATE jrn_events SET at = ? WHERE i = ?", (at, i))
        assert cur.rowcount == 1, f"подготовка: события {i} нет в журнале"


def table(j: Jst, name: str, cols: str = "*") -> list[tuple[Any, ...]]:
    """Строки таблицы по первой колонке."""
    return sorted(tuple(r) for r in j.kernel.conn().execute(f"SELECT {cols} FROM {name}"))


def when(at: str) -> datetime:
    """Момент строки ISO 8601 с поясом."""
    got = datetime.fromisoformat(at)
    assert got.tzinfo is not None, f"момент без пояса: {at!r}"
    return got


# ── процесс открытия ─────────────────────────────────────────────────────────

def snapshot(main: Jst, path: Path, *, cs: int = 0, cb: int = 0, month: str = "2026-11") -> SnapMarks:
    """Снимок базы основы в файл и его отметки (п. 5)."""
    main.kernel.copy_to(path)
    con = sqlite3.connect(path)
    try:
        for t in JRN_TABLES:
            con.execute(f"DELETE FROM {t}")
        con.commit()
    finally:
        con.close()
    m = main.meta()
    return SnapMarks(line=main.store.line(), e=m.epoch, i=main.store.last_i(), cs=cs, cb=cb, month=month,
                     reset=False)


def ship(main: Jst, rsv: Jst, events: Sequence[JrnEvent], *, key: bytes = K) -> None:
    """События основы — в хранилище резерва, по эпохам подряд (п. 6)."""
    rec = main.store.records()
    by_e: dict[int, list[bytes]] = {}
    for ev in events:
        by_e.setdefault(ev.e, []).append(rec.seal_event(key, main.store.line(), ev))
    seg = rsv.store.segments()
    for e in sorted(by_e):
        seg.append_events(by_e[e])


def ship_raw(main: Jst, rsv: Jst, sealed: Sequence[bytes]) -> None:
    rsv.store.segments().append_events(list(sealed))


def counted(counters: Any) -> None:
    """Подставные счётчики процесса открытия: пачки и операции складываются."""
    counters.answer("deltas_apply", DeltasApplied(rows=1))
    for op in ("month_replay", "period_replay", "merge"):
        counters.answer(op, None)


def open_guest(rsv: Jst, path: Path, marks: SnapMarks, guest_dir: Path, *, button: bool = False,
               cut: Moment | None = None, counts: Callable[[Any], None] = counted) -> Opened:
    """Процесс открытия над базой гостя в файле `path` (п. 6)."""
    proc = over(path, guest_dir, guest=True)
    counts(proc.counters)
    try:
        return proc.store.opener().build(str(path), K, marks, str(rsv.keep_dir), str(guest_dir), button=button,
                                         cut=cut)
    finally:
        proc.kernel.close()


def reset_month(j: Jst, month: str) -> None:
    """Месяц последнего сброса счётчиков базы — записью владельца счётчиков (п. 8)."""
    with j.kernel.tx(owner="traffic") as cur:
        kstate.put(cur, "last_monthly_reset", month)


__all__ = ["DDL2", "EPOCH", "K", "K_OTHER", "NARROW_WIDE", "TOY2_REGISTRY", "counted", "make2", "open_guest", "over",
           "pair", "rebuild", "registry2", "reset_month", "ship", "ship_raw", "snapshot", "stamp_at", "table", "when"]
