"""own.py — свои события: выдача номеров, чтение для отправки, подтверждение второй стороной, захват, счёт пачек
клона.

События пишут триггеры захвата той же транзакцией, что и решение (`triggers.py`); здесь — то, что вокруг них.
Прочитанное отсюда второй стороне уходит только после `durable()` («сначала на диск, потом паре»). Свои
транзакции — владельца `reserve` с отметкой «счётчики»: записи журнала — не данные пользователей.
"""
from __future__ import annotations

import sqlite3
from typing import Final, get_args

from awgbot.agent.reserve.journal.store import moments
from awgbot.agent.reserve.journal.store._ctx import Ctx
from awgbot.agent.reserve.journal.store.model import EVENTS_PAGE, Epoch, JrnEvent, Num, Op
from awgbot.agent.reserve.journal.store.role import last_i
from awgbot.agent.reserve.journal.store.schema import COUNTS, EVENTS, META, SEEN

OPS: Final[tuple[Op, ...]] = get_args(Op)


def event_of(row: tuple[object, ...]) -> JrnEvent:
    """Строка `SELECT i, e, t, op, k, c, o, at` таблицы событий (или хвоста) → событие; образы — как лежат."""
    i, e, t, op, k, c, o, at = row
    if op not in OPS:
        raise ValueError(f"событие {i}: операция {op!r} вне перечня")
    return JrnEvent(i=int(str(i)), e=int(str(e)), t=str(t), op=OPS[OPS.index(str(op))], k=str(k),
                    c=None if c is None else str(c), o=None if o is None else str(o), at=str(at or ""))


class OwnPart:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def durable(self) -> None:
        self._ctx.durable()

    def last_i(self) -> Num:
        return last_i(self._ctx.kernel.conn())

    def first_i(self) -> Num:
        got = self._ctx.kernel.conn().execute(f"SELECT MIN(i) FROM {EVENTS}").fetchone()
        return int(got[0]) if got is not None and got[0] is not None else 0

    @staticmethod
    def copy_marks(cur: sqlite3.Cursor) -> tuple[Num, Num]:
        # номера выданные, а не наибольшие в таблицах: подтверждённые события и строки уже удалены
        if cur.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_sequence'").fetchone() \
                is None:
            return 0, 0
        seq = {str(r[0]): int(r[1]) for r in cur.execute(
            "SELECT name, seq FROM sqlite_sequence WHERE name IN (?, ?)", (EVENTS, COUNTS))}
        return seq.get(EVENTS, 0), seq.get(COUNTS, 0)

    def bump(self, upto: Num) -> None:
        with self._ctx.tx() as cur:
            if cur.execute("SELECT 1 FROM sqlite_sequence WHERE name = ?", (EVENTS,)).fetchone():
                cur.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = ? AND seq < ?",
                            (int(upto), EVENTS, int(upto)))
            else:
                cur.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (EVENTS, int(upto)))
            self._ctx.counters_only()

    def events_after(self, after: Num, limit: int = EVENTS_PAGE, epoch: Epoch | None = None) -> tuple[JrnEvent, ...]:
        sql, args = f"SELECT i, e, t, op, k, c, o, at FROM {EVENTS} WHERE i > ?", [int(after)]
        if epoch is not None:
            sql, args = sql + " AND e = ?", args + [int(epoch)]
        rows = self._ctx.kernel.conn().execute(sql + " ORDER BY i LIMIT ?", (*args, int(limit))).fetchall()
        return tuple(event_of(tuple(r)) for r in rows)

    def acked_put(self, i: Num, *, drop: bool = True) -> None:
        with self._ctx.tx() as cur:
            cur.execute(f"UPDATE {META} SET acked = ? WHERE id = 1 AND acked < ?", (int(i), int(i)))
            if drop:
                moments.keep(cur, int(i), self._ctx.classes.counted())     # до удаления событий
                cur.execute(f"DELETE FROM {EVENTS} WHERE i <= ?", (int(i),))
            self._ctx.counters_only()

    def capture_put(self, on: bool) -> bool:
        got = self._ctx.kernel.conn().execute(f"SELECT capture FROM {META} WHERE id = 1").fetchone()
        if bool(got[0] if got is not None else 0) == bool(on):
            return False                                  # сначала чтение: пустая запись будила бы чужие такты
        with self._ctx.tx() as cur:
            # свежая база (строки эпохи ещё нет): захват включается сразу, строка — со значениями по умолчанию,
            # как до первой смены роли
            cur.execute(f"INSERT OR IGNORE INTO {META} (id) VALUES (1)")
            cur.execute(f"UPDATE {META} SET capture = ? WHERE id = 1 AND capture <> ?", (int(on), int(on)))
            changed = cur.rowcount > 0
            if changed and not on:                        # накопленное больше не понадобится
                moments.clear(cur)
                cur.execute(f"DELETE FROM {EVENTS}")
                cur.execute(f"DELETE FROM {COUNTS}")
            self._ctx.counters_only()
        return changed

    def seen_reset(self, host: str) -> None:
        with self._ctx.tx() as cur:
            cur.execute(f"DELETE FROM {SEEN} WHERE host = ?", (str(host),))
            self._ctx.counters_only()


__all__ = ["OPS", "OwnPart", "event_of"]
