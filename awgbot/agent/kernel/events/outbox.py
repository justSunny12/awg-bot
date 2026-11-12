"""outbox.py — очередь событий в таблице `ev_outbox`: весь её SQL.

Таблица — местная: ни в резервную копию, ни в реплику второму серверу она не
идёт. Событие ждёт подтверждения подписчика или срока; подтверждённые и
снятые строки остаются на срок хранения — по ним команда терминала показывает
последние события и по ним же работает правило «один раз» (`dedup`).

Транзакции — ядра: запись события ложится в транзакцию действия, которое его
выпустило (откат действия — события нет).
"""
from __future__ import annotations

import json
import sqlite3
from typing import Final, Iterable, Sequence

from ..db import Kernel
from .items import ACKED, EXPIRED, FAILED, NEW, REPLACED, Event, To

_COLS: Final = ("seq, eid, at, kind, variant, role, pid, urgency, fields, thread, until, state, acked_by, "
                "mailed, flaw, actions")
CRITICAL: Final = "critical"


def _event(row: sqlite3.Row | tuple[object, ...]) -> Event:
    (seq, eid, at, kind, variant, role, pid, urgency, fields, thread, until, state, acked_by, mailed, flaw,
     actions) = row
    return Event(seq=int(str(seq)), eid=int(str(eid)), at=str(at), kind=str(kind), variant=str(variant),
                 role=str(role), pid=int(str(pid)), urgency=str(urgency), fields=json.loads(str(fields)),
                 thread=str(thread), until=str(until), state=str(state), acked_by=str(acked_by),
                 mailed=str(mailed), flaw=str(flaw), actions=tuple(json.loads(str(actions))))


class Outbox:
    """Хранилище очереди событий."""

    def __init__(self, kernel: Kernel) -> None:
        self._kernel: Final = kernel

    # ── запись ───────────────────────────────────────────────────────────────

    def put(self, *, at: str, kind: str, variant: str, urgency: str, fields: str, thread: str, dedup: str,
            until: str, flaw: str, to: Sequence[To], actions: Sequence[str] = ()) -> tuple[int, ...]:
        """Строка на адресата, общий номер события — номер первой строки. Ответ — номера строк."""
        seqs: list[int] = []
        with self._kernel.tx() as cur:
            eid = 0
            for one in to:
                cur.execute("INSERT INTO ev_outbox (eid, at, kind, variant, role, pid, urgency, fields, thread, "
                            "dedup, until, flaw, actions) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (eid, at, kind, variant, one.role, int(one.pid), urgency, fields, thread, dedup,
                             until, flaw, json.dumps(list(actions))))
                seq = int(cur.lastrowid or 0)
                if not eid:
                    eid = seq
                    cur.execute("UPDATE ev_outbox SET eid = ? WHERE seq = ?", (eid, seq))
                seqs.append(seq)
        return tuple(seqs)

    def said(self, kind: str, dedup: str, to: To) -> bool:
        """Событие с этим ключом «один раз» этому адресату в очереди уже есть (в любом состоянии)."""
        with self._kernel.tx() as cur:
            return cur.execute("SELECT 1 FROM ev_outbox WHERE kind = ? AND dedup = ? AND role = ? AND pid = ? LIMIT 1",
                               (kind, dedup, to.role, int(to.pid))).fetchone() is not None

    def replace(self, thread: str, to: To, *, critical_too: bool) -> int:
        """Ждущие события нити у адресата — вытеснены; срочные — только когда пришёл отбой нити."""
        with self._kernel.tx() as cur:
            if critical_too:
                cur.execute("UPDATE ev_outbox SET state = ? WHERE state = ? AND thread = ? AND role = ? AND pid = ?",
                            (REPLACED, NEW, thread, to.role, int(to.pid)))
            else:
                cur.execute("UPDATE ev_outbox SET state = ? WHERE state = ? AND thread = ? AND role = ? AND pid = ? "
                            "AND urgency != ?", (REPLACED, NEW, thread, to.role, int(to.pid), CRITICAL))
            return int(cur.rowcount)

    def supersede(self, thread: str, kind: str, variant: str, to: To) -> str:
        """Ждущие события нити с тем же именем и вариантом у адресата — вытеснены, и срочные тоже:
        новое говорит то же самое свежее. Ответ — отметка письма вытесненного (пусто — письма не
        было): её получает новое событие, и второе письмо о том же не уходит."""
        with self._kernel.tx() as cur:
            rows = cur.execute("SELECT seq, mailed FROM ev_outbox WHERE state = ? AND thread = ? AND kind = ? "
                               "AND variant = ? AND role = ? AND pid = ? ORDER BY seq",
                               (NEW, thread, kind, variant, to.role, int(to.pid))).fetchall()
            if not rows:
                return ""
            cur.execute("UPDATE ev_outbox SET state = ? WHERE state = ? AND thread = ? AND kind = ? AND variant = ? "
                        "AND role = ? AND pid = ?", (REPLACED, NEW, thread, kind, variant, to.role, int(to.pid)))
            return next((str(r[1]) for r in reversed(rows) if r[1]), "")

    def withdraw(self, thread: str, to: To | None = None) -> int:
        """Ждущие события нити — сняты (вытеснены): говорить стало не о чем. `to` — только у этого
        адресата; не назван — у всех."""
        sql = "UPDATE ev_outbox SET state = ? WHERE state = ? AND thread = ?"
        args: list[object] = [REPLACED, NEW, thread]
        if to is not None:
            sql += " AND role = ? AND pid = ?"
            args += [to.role, int(to.pid)]
        with self._kernel.tx() as cur:
            cur.execute(sql, args)
            return int(cur.rowcount)

    def mailed_put(self, seq: int, mailed: str) -> None:
        """Отметка письма — строке, сменившей вытесненную."""
        with self._kernel.tx() as cur:
            cur.execute("UPDATE ev_outbox SET mailed = ? WHERE seq = ?", (mailed, int(seq)))

    def expire(self, now: str) -> int:
        """Ждущие события, чей срок вышел, — сняты."""
        with self._kernel.tx() as cur:
            cur.execute("UPDATE ev_outbox SET state = ? WHERE state = ? AND until != '' AND until <= ?",
                        (EXPIRED, NEW, now))
            return int(cur.rowcount)

    def ack(self, seq: int, channel: str, now: str) -> Event | None:
        """Подтвердить ждущую строку; ответ — она же до подтверждения, `None` — не ждала."""
        with self._kernel.tx(immediate=True) as cur:
            row = cur.execute(f"SELECT {_COLS} FROM ev_outbox WHERE seq = ? AND state = ?", (int(seq), NEW)).fetchone()
            if row is None:
                return None
            cur.execute("UPDATE ev_outbox SET state = ?, acked_by = ?, acked_at = ? WHERE seq = ?",
                        (ACKED, channel, now, int(seq)))
            return _event(row)

    def fail(self, seq: int, channel: str, now: str) -> bool:
        """Адресату в канале не доставить: ждущая строка снята."""
        with self._kernel.tx() as cur:
            cur.execute("UPDATE ev_outbox SET state = ?, acked_by = ?, acked_at = ? WHERE seq = ? AND state = ?",
                        (FAILED, channel, now, int(seq), NEW))
            return int(cur.rowcount) > 0

    def mail_claim(self, seq: int, now: str) -> Event | None:
        """Занять письмо по ждущему событию: отметка ставится до отправки, чтобы два такта не
        написали дважды. Ответ — строка; `None` — не ждёт или письмо уже занято."""
        with self._kernel.tx(immediate=True) as cur:
            row = cur.execute(f"SELECT {_COLS} FROM ev_outbox WHERE seq = ? AND state = ? AND mailed = ''",
                              (int(seq), NEW)).fetchone()
            if row is None:
                return None
            cur.execute("UPDATE ev_outbox SET mailed = ? WHERE seq = ?", (now, int(seq)))
            return _event(row)

    def mail_release(self, seq: int) -> None:
        """Письмо не ушло: отметка прочь — попробует следующий повод."""
        with self._kernel.tx() as cur:
            cur.execute("UPDATE ev_outbox SET mailed = '' WHERE seq = ?", (int(seq),))

    # ── чтение ───────────────────────────────────────────────────────────────

    def waiting(self, since: int = 0, limit: int = 0, roles: Iterable[str] | None = None) -> list[Event]:
        """Ждущие события с номером больше `since` по порядку; `roles` — только этим ролям."""
        sql = f"SELECT {_COLS} FROM ev_outbox WHERE state = ? AND seq > ?"
        args: list[object] = [NEW, int(since)]
        if roles is not None:
            names = sorted(set(roles))
            if not names:
                return []
            sql += " AND role IN (" + ", ".join("?" for _ in names) + ")"
            args += names
        sql += " ORDER BY seq"
        if limit > 0:
            sql += " LIMIT ?"
            args.append(int(limit))
        with self._kernel.tx() as cur:
            return [_event(r) for r in cur.execute(sql, args).fetchall()]

    def get(self, seq: int) -> Event | None:
        with self._kernel.tx() as cur:
            row = cur.execute(f"SELECT {_COLS} FROM ev_outbox WHERE seq = ?", (int(seq),)).fetchone()
            return None if row is None else _event(row)

    def recent(self, last: int, prefix: str = "", before: int = 0) -> list[Event]:
        """Последние `last` строк в порядке выпуска; `prefix` — начало имени события (область);
        `before` — только строки с номером меньше (страница вглубь; 0 — с конца)."""
        like = prefix.replace("\\", "").replace("%", "").replace("_", "\\_") + "%"
        sql = f"SELECT {_COLS} FROM ev_outbox WHERE kind LIKE ? ESCAPE '\\'"
        args: list[object] = [like]
        if before > 0:
            sql += " AND seq < ?"
            args.append(int(before))
        with self._kernel.tx() as cur:
            rows = cur.execute(sql + " ORDER BY seq DESC LIMIT ?", (*args, max(0, int(last)))).fetchall()
        return [_event(r) for r in reversed(rows)]

    # ── уборка ───────────────────────────────────────────────────────────────

    def purge(self, before: str, keep: int, batch: int) -> int:
        """Строки, которые уже не ждут: старше `before` — прочь; сверх `keep` последних — тоже.
        Ждущие не трогаются: их снимает срок жизни или подтверждение."""
        gone = 0
        with self._kernel.tx() as cur:
            cur.execute("DELETE FROM ev_outbox WHERE seq IN (SELECT seq FROM ev_outbox WHERE state != ? AND at < ? "
                        "LIMIT ?)", (NEW, before, int(batch)))
            gone += int(cur.rowcount)
            cur.execute("DELETE FROM ev_outbox WHERE seq IN (SELECT seq FROM ev_outbox WHERE state != ? "
                        "ORDER BY seq DESC LIMIT ? OFFSET ?)", (NEW, int(batch), max(0, int(keep))))
            gone += int(cur.rowcount)
        return gone
