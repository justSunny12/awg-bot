"""role.py — смена роли журнала в транзакции перехода автомата и запись о самой паре в следовании.

Каждый метод смены роли пишет курсором вызывающего (транзакция движка): роль и строка автомата — одной фиксацией.
Переход эпохи на диск — барьером сразу после фиксации (`Ctx.epoch_to_disk`): пропажа питания не оставит на диске
прежнюю роль. Отказ сторожа хвоста (`TailClash`) — до первой записи либо с откатом к точке сохранения: ничего не
меняется, даже если вызывающий отказ поймает и продолжит транзакцию.

Ограждение — причины держателя-себя (`fence`): роль `fenced`, пока причина есть. Причины живут, пока держатель
этот процесс; уход права второй стороне их снимает (у держателя-второй стороны ограждать нечего), передача права
себе роль не открывает, если причины остались.
"""
from __future__ import annotations

import sqlite3
from contextlib import AbstractContextManager, contextmanager
from typing import Final, Iterator, Literal

from awgbot.agent.reserve.journal.store import meta as _meta
from awgbot.agent.reserve.journal.store._ctx import NOW_SQL, Ctx
from awgbot.agent.reserve.journal.store.model import (Epoch, Holder, JrnMeta, Num, Rearmed, RoleWhy, TailClash)
from awgbot.agent.reserve.journal.store.schema import EVENTS, META, TAIL
from awgbot.agent.reserve.model import FenceWhy
from awgbot.agent.reserve.res.model import JrnRole

_SEQ: Final = "sqlite_sequence"
_REARM: Final = "jrn_rearm"                              # точка сохранения возврата права записи гостю

# свои неподтверждённые события этой эпохи
_OWN: Final = (f"i > (SELECT acked FROM {META} WHERE id = 1) AND e = (SELECT epoch FROM {META} WHERE id = 1)")


def last_i(con: sqlite3.Cursor | sqlite3.Connection) -> Num:
    """Последний номер события, когда-либо выданный базой (номера не переиспользуются, кроме `rearm`)."""
    got = con.execute(f"SELECT seq FROM {_SEQ} WHERE name = ?", (EVENTS,)).fetchone()
    return int(got[0]) if got is not None and got[0] is not None else 0


class RolePart:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    # ── передача права записи ────────────────────────────────────────────────
    def pass_(self, cur: sqlite3.Cursor, *, holder: Holder, role: Literal["holder", "following"], why: RoleWhy,
              fork: Num | None = None, epoch: Epoch | None = None, keep_own: bool = False) -> JrnMeta | None:
        m = _meta.read(cur)
        same_role = m.role == role or (role == "holder" and m.role == "fenced")
        if m.holder == holder and same_role and (epoch is None or m.epoch >= epoch):
            return None
        new_e = max(m.epoch + 1, int(epoch or 0))
        point = last_i(cur) if fork is None else int(fork)
        return self._set(cur, why, epoch=new_e, holder=holder, role=role, fork=point, keep_own=keep_own)

    def adopt(self, cur: sqlite3.Cursor, epoch: Epoch, *, why: RoleWhy, fork: Num | None = None) -> JrnMeta | None:
        m = _meta.read(cur)
        if epoch < m.epoch or (epoch == m.epoch and m.holder == "peer"):
            return None
        point = last_i(cur) if fork is None else int(fork)
        return self._set(cur, why, epoch=int(epoch), holder="peer", role="following", fork=point)

    def hand_over(self, cur: sqlite3.Cursor, *, why: RoleWhy) -> JrnMeta | None:
        cur.execute(f"UPDATE {META} SET why = why WHERE id = 1")     # замок записи — до проверки
        got = cur.execute(f"SELECT epoch, acked FROM {META} WHERE id = 1").fetchone()
        if got is None:
            return None
        epoch, acked = int(got[0]), int(got[1])
        if cur.execute(f"SELECT 1 FROM {EVENTS} WHERE e = ? AND i > ? LIMIT 1", (epoch, acked)).fetchone():
            return None
        cur.execute(f"UPDATE {META} SET epoch = ?, holder = 'peer', role = 'following', fence = '', fork_i = ?, "
                    f"applied = ?, changed_at = {NOW_SQL}, why = ? WHERE id = 1", (epoch + 1, acked, acked, why))
        self._ctx.epoch_to_disk()
        return _meta.read(cur)

    def lift(self, cur: sqlite3.Cursor, epoch: Epoch, *, why: RoleWhy) -> JrnMeta | None:
        m = _meta.read(cur)
        if m.role != "holder" or epoch <= m.epoch:
            return None
        # свои неподтверждённые события — под новый номер: эпоха — метка периода писателя, а не их содержания
        cur.execute(f"UPDATE {EVENTS} SET e = ? WHERE e = ? AND i > (SELECT acked FROM {META} WHERE id = 1)",
                    (int(epoch), m.epoch))
        cur.execute(f"UPDATE {META} SET epoch = ?, changed_at = {NOW_SQL}, why = ? WHERE id = 1", (int(epoch), why))
        self._ctx.epoch_to_disk()
        return _meta.read(cur)

    def follow_epoch(self, cur: sqlite3.Cursor, epoch: Epoch) -> None:
        cur.execute(f"UPDATE {META} SET epoch = ? WHERE id = 1 AND role = 'following' AND holder = 'peer'",
                    (int(epoch),))
        if cur.rowcount:
            self._ctx.epoch_to_disk()

    def repoint(self, cur: sqlite3.Cursor, fork: Num, *, why: RoleWhy) -> bool:
        # поверх применённого точку не переставить: только пока после прежней точки ничего не применено
        cur.execute(f"UPDATE {META} SET applied = ?, fork_i = ?, changed_at = {NOW_SQL}, why = ? WHERE id = 1 "
                    "AND role = 'following' AND holder = 'peer' AND applied = fork_i", (int(fork), int(fork), why))
        done = cur.rowcount > 0
        if done:
            self._ctx.epoch_to_disk()
        return done

    # ── ограждение ───────────────────────────────────────────────────────────
    def fence(self, cur: sqlite3.Cursor, why: FenceWhy) -> JrnMeta | None:
        m = _meta.read(cur)
        if m.holder != "self" or why in m.fence:
            return None
        role: JrnRole = "fenced" if m.role != "following" else m.role
        return self._fence_set(cur, (*m.fence, why), role, f"fence_{why}")

    def unfence(self, cur: sqlite3.Cursor, why: FenceWhy) -> JrnMeta | None:
        m = _meta.read(cur)
        if why not in m.fence:
            return None
        left = tuple(w for w in m.fence if w != why)
        role: JrnRole = "holder" if not left and m.role == "fenced" else m.role
        return self._fence_set(cur, left, role, f"unfence_{why}")

    def _fence_set(self, cur: sqlite3.Cursor, fence: tuple[FenceWhy, ...], role: JrnRole, why: str) -> JrnMeta:
        cur.execute(f"UPDATE {META} SET fence = ?, role = ?, changed_at = {NOW_SQL}, why = ? WHERE id = 1",
                    (_meta.fence_text(fence), role, why))
        self._ctx.epoch_to_disk()
        return _meta.read(cur)

    # ── возврат права записи гостю ───────────────────────────────────────────
    def rearm(self, cur: sqlite3.Cursor, *, why: RoleWhy, finalize_at: Num | None = None) -> Rearmed:
        cur.execute(f"UPDATE {META} SET why = why WHERE id = 1")     # замок записи — до проверки
        cur.execute(f"SAVEPOINT {_REARM}")
        try:
            got = self._rearm(cur, why, finalize_at)
        except BaseException:
            cur.execute(f"ROLLBACK TO {_REARM}")
            cur.execute(f"RELEASE {_REARM}")
            raise
        cur.execute(f"RELEASE {_REARM}")
        self._ctx.epoch_to_disk()
        return got

    def _rearm(self, cur: sqlite3.Cursor, why: RoleWhy, finalize_at: Num | None) -> Rearmed:
        finalized = 0
        if finalize_at is not None:
            # сторож не пустил — хвост остаётся отложенным, а не откаченным с точкой, которую держатель не примет
            if self._ctx.finalize_held is None:
                raise RuntimeError("откат отложенного хвоста не собран: rearm с finalize_at")
            finalized = int(self._ctx.finalize_held(cur, int(finalize_at)))
        got = cur.execute(f"SELECT epoch, holder, applied, acked FROM {META} WHERE id = 1").fetchone()
        if got is None or got[1] == "self":
            raise TailClash("holder_here")
        epoch, fork, acked = int(got[0]) + 1, int(got[2]), int(got[3])
        held = [int(r[0]) for r in cur.execute(f"SELECT i FROM {TAIL} WHERE state = 'hold' ORDER BY i").fetchall()]
        if held and (fork != acked or held != list(range(fork + 1, fork + 1 + len(held)))):
            raise TailClash("not_after_fork")
        if cur.execute(f"SELECT 1 FROM {EVENTS} WHERE i > ? LIMIT 1", (fork,)).fetchone():
            raise TailClash("events_after_fork")
        # отложенный хвост — обратно в события под новую эпоху теми же номерами; иначе счётчик номеров — до точки
        cur.execute(f"INSERT INTO {EVENTS} (i, e, t, op, k, c, o, at) SELECT i, ?, t, op, k, c, o, at FROM {TAIL} "
                    "WHERE state = 'hold'", (epoch,))
        cur.execute(f"DELETE FROM {TAIL} WHERE state = 'hold'")
        cur.execute(f"DELETE FROM {_SEQ} WHERE name = ?", (EVENTS,))
        cur.execute(f"INSERT INTO {_SEQ} (name, seq) VALUES (?, ?)", (EVENTS, fork + len(held)))
        cur.execute(f"UPDATE {META} SET epoch = ?, holder = 'self', role = 'holder', fence = '', fork_i = ?, "
                    f"changed_at = {NOW_SQL}, why = ? WHERE id = 1", (epoch, fork, why))
        top = last_i(cur)
        mine = [int(r[0]) for r in cur.execute(f"SELECT i FROM {EVENTS} WHERE i > ? ORDER BY i", (fork,)).fetchall()]
        if top != fork + len(held) or mine != held:
            raise TailClash("events_after_fork")          # номера после точки — не ровно события новой эпохи подряд
        return Rearmed(meta=_meta.read(cur), finalized=finalized)

    # ── запись о самой паре в следовании ─────────────────────────────────────
    def aside(self) -> AbstractContextManager[sqlite3.Cursor]:
        return self._aside()

    @contextmanager
    def _aside(self) -> Iterator[sqlite3.Cursor]:
        """Отметку применения другие соединения не видят; отказ внутри откатывает и её."""
        with self._ctx.tx(immediate=True) as cur:
            cur.execute(f"UPDATE {META} SET applying = 1 WHERE id = 1")
            try:
                yield cur
            finally:
                cur.execute(f"UPDATE {META} SET applying = 0 WHERE id = 1")

    # ── общий переход ────────────────────────────────────────────────────────
    def _set(self, cur: sqlite3.Cursor, why: RoleWhy, *, epoch: Epoch, holder: Holder,
             role: Literal["holder", "following"], fork: Num, keep_own: bool = False) -> JrnMeta:
        """Уход в следование от чужого держателя: свои события, которых вторая сторона не подтвердила, — в хвост
        `hold` (события держателя лягут под теми же номерами и затёрли бы их); `keep_own` — оставить их в базе
        (возврат: основа их ждёт и применит). Хвост `wait` под теми же номерами, что свои события, — гость после
        возврата ему права записи ещё не перенёс его: уступка заменила бы его строки — `TailClash`, до первой
        записи (хвост из открытия лежит под своими ключами)."""
        to_follow = holder == "peer" and role == "following" and not keep_own
        if to_follow and cur.execute(
                f"SELECT 1 FROM {TAIL} WHERE state = 'wait' AND i IN (SELECT i FROM {EVENTS} WHERE {_OWN}) "
                "LIMIT 1").fetchone():
            raise TailClash("wait_clash")
        cur.execute(f"INSERT OR IGNORE INTO {META} (id) VALUES (1)")
        if to_follow:
            # хвост — отложен: откат и отправка — когда известна точка расхождения
            cur.execute(f"INSERT OR REPLACE INTO {TAIL} (i, e, t, op, k, c, o, at, state) "
                        f"SELECT i, e, t, op, k, c, o, at, 'hold' FROM {EVENTS} WHERE {_OWN}")
            cur.execute(f"DELETE FROM {EVENTS} WHERE {_OWN}")
        fence = _meta.read(cur).fence if holder == "self" else ()
        stored: JrnRole = "fenced" if holder == "self" and role == "holder" and fence else role
        # события держателя пойдут с точки + 1: применённое — по точку расхождения
        applied = ", applied = ?" if to_follow else ""
        args: tuple[object, ...] = (epoch, holder, stored, _meta.fence_text(fence), fork,
                                    *((fork,) if to_follow else ()), why)
        cur.execute(f"UPDATE {META} SET epoch = ?, holder = ?, role = ?, fence = ?, fork_i = ?{applied}, "
                    f"changed_at = {NOW_SQL}, why = ? WHERE id = 1", args)
        self._ctx.epoch_to_disk()
        return _meta.read(cur)


__all__ = ["RolePart", "last_i"]
