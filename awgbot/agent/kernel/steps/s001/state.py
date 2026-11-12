"""state.py — часть шага 1: состояние из общей таблицы — по таблицам владельцев.

Что делает:
- создаёт таблицы состояния владельцев, идентичности, служб ядра и журнала
  данных резерва — по тем же описаниям, что и свежая база (`kernel/tables.py`);
- раскладывает строки прежней общей таблицы по реестру владения: ключ и
  значение дословно (пустое значение — тоже значение);
- снятые ключи (писателя у них давно нет) не переносит и называет в журнале;
- на ключе без записи реестра останавливается с его именем: молча потерять
  или положить «куда-нибудь» строку живой установки нельзя — база остаётся
  как была, служба не стартует;
- сбрасывает эпоху и журнал данных резерва, как это делает восстановление из
  резервной копии: события прежней раскладки новой не читаются, пара после
  старта сверится и пришлёт снимок;
- удаляет прежнюю общую таблицу.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Final

from awgbot.proto import owners

from ... import tables
from ...errors import StepUnownedError
from ...migrate import Counts, Ctx, Tally

TITLE: Final = "состояние по таблицам владельцев"      # имя части — в строках об отказе по ключу без владельца
FORMER: Final = "server_state"                          # общая таблица состояния прежней раскладки
JOURNAL: Final = ("jrn_meta", "jrn_events", "jrn_tail", "jrn_counts", "jrn_seen", "jrn_moments")
PLACED: Final = "разложено"
RETIRED: Final = "снято"
_STORE_TZ: Final = timezone(timedelta(hours=3))        # пояс хранения моментов базы


def _names(con: sqlite3.Connection) -> set[str]:
    return {str(r[0]) for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def run(con: sqlite3.Connection, ctx: Ctx) -> Counts:
    tables.ensure_state(con)
    tables.ensure_identity(con)
    tables.ensure_services(con)
    tables.ensure_journal(con)
    have = _names(con)
    placed = retired = before = 0
    if FORMER in have:
        reg = owners.load()
        rows = con.execute(f"SELECT key, value FROM {FORMER} ORDER BY key").fetchall()
        before = len(rows)
        now = datetime.now(_STORE_TZ).isoformat(timespec="seconds")
        by_table: dict[str, list[tuple[str, str, str]]] = {}
        gone: list[str] = []
        unowned: list[str] = []
        for key, value in rows:
            rec = reg.find_state(key) if isinstance(key, str) else None
            if rec is None:
                unowned.append(repr(key) if not isinstance(key, str) else key)
            elif rec.retired:
                gone.append(key)
            else:
                by_table.setdefault(rec.table, []).append((key, value, now))
        if unowned:
            raise StepUnownedError(ctx.number, TITLE, tuple(unowned))
        for table, batch in by_table.items():
            con.executemany(f"INSERT INTO {table} (key, value, updated_at) VALUES (?, ?, ?)", batch)
            placed += len(batch)
        retired = len(gone)
        if gone:
            ctx.log.info("схема: шаг %d — сняты ключи состояния без писателя: %s", ctx.number, ", ".join(gone))
        con.execute(f"DROP TABLE {FORMER}")
    for table in JOURNAL:
        if table in have:
            con.execute(f"DELETE FROM {table}")
    ctx.log.info("схема: шаг %d — ключей состояния было %d, разложено %d, снято %d",
                 ctx.number, before, placed, retired)
    return {FORMER: Tally(before=before, accounted={PLACED: placed, RETIRED: retired})}
