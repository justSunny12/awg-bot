"""store.py — таблицы каркаса автоматов: строка автомата, очередь действий после фиксации, журнал переходов.

Единственное место, где имена `rsv_machine`, `rsv_effect`, `rsv_trace` стоят литералом. Все функции работают в
транзакции вызывающего (курсор — аргументом): фиксацию делает движок, одна на переход.

Очередь действий: `wait` — ждёт исполнения, `run` — исполняется, `done` — исход записан, `gone` — переход автомата
дальше сделал действие ненужным. Журнал переходов — `TRACE_KEEP` строк по кругу.
"""
from __future__ import annotations

import sqlite3
from typing import Final, cast

from awgbot.agent.kernel.schema import Table
from awgbot.agent.reserve.fsm import codec
from awgbot.agent.reserve.fsm.table import Due, MachineKey, Row
from awgbot.proto.types import Moment

TRACE_KEEP: Final = 2000

RSV_MACHINE: Final = Table("rsv_machine", ("""
CREATE TABLE rsv_machine (
    machine    TEXT PRIMARY KEY,
    state      TEXT    NOT NULL,
    step       TEXT    NOT NULL DEFAULT '',
    episode    TEXT    NOT NULL DEFAULT '',        -- 16 hex; пусто — эпизода нет
    epoch      INTEGER NOT NULL DEFAULT 0,
    rev        INTEGER NOT NULL DEFAULT 0,         -- номер перехода: ключ идемпотентности действий
    entered_at TEXT    NOT NULL,
    due_at     TEXT,                               -- срок моментом (экрану и после перезагрузки)
    due_mono   REAL,                               -- срок по монотонным часам загрузки `due_boot`
    due_boot   TEXT,
    tries      INTEGER NOT NULL DEFAULT 0,
    why        TEXT    NOT NULL DEFAULT '',
    data       TEXT    NOT NULL
)""",))

RSV_EFFECT: Final = Table("rsv_effect", ("""
CREATE TABLE rsv_effect (
    n       INTEGER PRIMARY KEY AUTOINCREMENT,     -- порядок постановки
    key     TEXT    NOT NULL UNIQUE,               -- machine:episode:rev:n
    machine TEXT    NOT NULL,
    body    TEXT    NOT NULL,
    state   TEXT    NOT NULL,                      -- wait | run | done | gone
    tries   INTEGER NOT NULL DEFAULT 0,
    result  TEXT    NOT NULL DEFAULT ''
)""", "CREATE INDEX rsv_effect_state ON rsv_effect(state, n)"))

RSV_TRACE: Final = Table("rsv_trace", ("""
CREATE TABLE rsv_trace (
    n       INTEGER PRIMARY KEY AUTOINCREMENT,
    at      TEXT    NOT NULL,
    machine TEXT    NOT NULL,
    src     TEXT    NOT NULL,
    event   TEXT    NOT NULL,
    dst     TEXT    NOT NULL,
    rev     INTEGER NOT NULL,
    rule    TEXT    NOT NULL DEFAULT ''            -- номер сработавшей строки таблицы
)""",))

TABLES: Final = (RSV_MACHINE, RSV_EFFECT, RSV_TRACE)

Effect = tuple[int, str, MachineKey, object, int]         # номер, ключ, автомат, действие, попыток
Trace = tuple[str, MachineKey, str, str, str, int]


def spot(state: str, step: str) -> str:
    """Место автомата строкой журнала и условия таблицы: «состояние» либо «состояние/шаг»."""
    return f"{state}/{step}" if step else state


# ── строка автомата ──────────────────────────────────────────────────────────
class Rows:
    """Хранилище строки автомата по умолчанию (`engine.Store`) — таблица `rsv_machine`."""

    def load(self, cur: sqlite3.Cursor, key: MachineKey) -> Row | None:
        got = cur.execute(
            "SELECT state, step, episode, epoch, rev, entered_at, due_at, due_mono, due_boot, tries, why, data "
            "FROM rsv_machine WHERE machine = ?", (key,)).fetchone()
        if got is None:
            return None
        due = None
        if got[6] is not None and got[7] is not None and got[8] is not None:
            due = Due(at=Moment(str(got[6])), mono=float(got[7]), boot=str(got[8]))
        return Row(machine=key, state=str(got[0]), step=str(got[1]), episode=str(got[2]), epoch=int(got[3]),
                   rev=int(got[4]), entered=Moment(str(got[5])), due=due, tries=int(got[9]), why=str(got[10]),
                   data=codec.load(str(got[11])))

    def save(self, cur: sqlite3.Cursor, row: Row) -> None:
        due = row.due
        cur.execute(
            "INSERT INTO rsv_machine (machine, state, step, episode, epoch, rev, entered_at, due_at, due_mono, "
            "due_boot, tries, why, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(machine) DO UPDATE SET state = excluded.state, step = excluded.step, "
            "episode = excluded.episode, epoch = excluded.epoch, rev = excluded.rev, "
            "entered_at = excluded.entered_at, due_at = excluded.due_at, due_mono = excluded.due_mono, "
            "due_boot = excluded.due_boot, tries = excluded.tries, why = excluded.why, data = excluded.data",
            (row.machine, row.state, row.step, row.episode, int(row.epoch), int(row.rev), str(row.entered),
             None if due is None else str(due.at), None if due is None else float(due.mono),
             None if due is None else str(due.boot), int(row.tries), row.why, codec.dump(row.data)))


# ── очередь действий ─────────────────────────────────────────────────────────
def effect_put(cur: sqlite3.Cursor, key: str, machine: MachineKey, effect: object) -> bool:
    """Поставить действие; тот же ключ второй раз — не ставится (`False`)."""
    cur.execute("INSERT OR IGNORE INTO rsv_effect (key, machine, body, state) VALUES (?, ?, ?, 'wait')",
                (key, machine, codec.dump(effect)))
    return int(cur.rowcount) > 0


def effects_gone(cur: sqlite3.Cursor, machine: MachineKey) -> int:
    """Автомат ушёл дальше: его ждущие действия прежних переходов больше не нужны (зовётся до постановки действий
    нового перехода; исполняемое доисполнится — его исход таблица примет или пропустит)."""
    cur.execute("UPDATE rsv_effect SET state = 'gone' WHERE machine = ? AND state = 'wait'", (machine,))
    return int(cur.rowcount)


def effects_rewait(cur: sqlite3.Cursor) -> int:
    """Старт процесса: действие, застигнутое перезапуском посреди исполнения, ждёт снова."""
    cur.execute("UPDATE rsv_effect SET state = 'wait' WHERE state = 'run'")
    return int(cur.rowcount)


def effects_waiting(cur: sqlite3.Cursor) -> list[Effect]:
    """Первое ждущее действие каждого автомата, у которого сейчас ничего не исполняется, — по порядку постановки."""
    out: list[Effect] = []
    for n, key, machine, body, tries in cur.execute(
            "SELECT n, key, machine, body, tries FROM rsv_effect e WHERE state = 'wait' AND n = ("
            "SELECT MIN(n) FROM rsv_effect WHERE machine = e.machine AND state IN ('wait', 'run')) "
            "ORDER BY n").fetchall():
        out.append((int(n), str(key), cast(MachineKey, str(machine)), codec.load(str(body)), int(tries)))
    return out


def effect_state(cur: sqlite3.Cursor, key: str) -> str:
    got = cur.execute("SELECT state FROM rsv_effect WHERE key = ?", (key,)).fetchone()
    return "" if got is None else str(got[0])


def effect_run(cur: sqlite3.Cursor, key: str) -> bool:
    """Взять действие в исполнение; уже не ждёт (другой поток, `gone`) — `False`."""
    cur.execute("UPDATE rsv_effect SET state = 'run' WHERE key = ? AND state = 'wait'", (key,))
    return int(cur.rowcount) > 0


def effect_done(cur: sqlite3.Cursor, key: str, result: object) -> bool:
    """Исход записан; действие уже закрыто — `False` (исход второй раз автомату не идёт)."""
    cur.execute("UPDATE rsv_effect SET state = 'done', result = ? WHERE key = ? AND state = 'run'",
                (codec.dump(result), key))
    return int(cur.rowcount) > 0


def effect_close(cur: sqlite3.Cursor, key: str, result: object) -> str | None:
    """Исход пришёл извне (подтверждение второй стороны): действие, ещё не закрытое (ждёт повтора или исполняется),
    закрывается этим исходом. Ответ — автомат действия; действия нет или оно уже закрыто — `None`."""
    row = cur.execute("SELECT machine FROM rsv_effect WHERE key = ? AND state IN ('wait', 'run')", (key,)).fetchone()
    if row is None:
        return None
    cur.execute("UPDATE rsv_effect SET state = 'done', result = ? WHERE key = ? AND state IN ('wait', 'run')",
                (codec.dump(result), key))
    return str(row[0]) if int(cur.rowcount) > 0 else None


def effect_back(cur: sqlite3.Cursor, key: str) -> None:
    """Исхода нет — действие ждёт повтора."""
    cur.execute("UPDATE rsv_effect SET state = 'wait', tries = tries + 1 WHERE key = ? AND state = 'run'", (key,))


def effects_sweep(cur: sqlite3.Cursor, keep: int) -> None:
    """Закрытые действия (`done`, `gone`) — не больше `keep` последних."""
    cur.execute("DELETE FROM rsv_effect WHERE state IN ('done', 'gone') AND n <= ("
                "SELECT COALESCE(MAX(n), 0) FROM rsv_effect) - ?", (int(keep),))


# ── журнал переходов ─────────────────────────────────────────────────────────
def trace_put(cur: sqlite3.Cursor, at: Moment, machine: MachineKey, src: str, event: str, dst: str, rev: int,
              rule: str) -> None:
    cur.execute("INSERT INTO rsv_trace (at, machine, src, event, dst, rev, rule) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (str(at), machine, src, event, dst, int(rev), rule))
    cur.execute("DELETE FROM rsv_trace WHERE n <= ? - ?", (int(cur.lastrowid or 0), TRACE_KEEP))


def trace_last(cur: sqlite3.Cursor, last: int) -> tuple[Trace, ...]:
    got = cur.execute("SELECT at, machine, src, event, dst, rev FROM rsv_trace ORDER BY n DESC LIMIT ?",
                      (max(0, int(last)),)).fetchall()
    return tuple((str(a), cast(MachineKey, str(m)), str(src), str(e), str(d), int(r))
                 for a, m, src, e, d, r in reversed(got))


__all__ = ["Effect", "RSV_EFFECT", "RSV_MACHINE", "RSV_TRACE", "Rows", "TABLES", "TRACE_KEEP", "Trace", "effect_back",
           "effect_done", "effect_put", "effect_run", "effect_state", "effects_gone", "effects_rewait",
           "effects_sweep", "effects_waiting", "spot", "trace_last", "trace_put"]
