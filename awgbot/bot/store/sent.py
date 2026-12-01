"""Журнал «отправлено, исход не назван»: строки очереди событий, которые уже ушли в Telegram, а подтверждение
агенту ещё не принято.

Запись ставится после первой удачной отправки строки и до вызова подтверждения; снимается после принятого
исхода. Если процесс бота упал между отправкой и подтверждением, строка придёт снова — по записи бот узнаёт её
и подтверждает без второй отправки. Узнаёт по всем четырём полям (номер строки, номер события, вид, момент):
после восстановления базы агента тот же номер строки мог занять другое событие.

Текстов в журнале нет — только номера, вид и моменты. В часть интерфейса резервной копии журнал не идёт: он
о строках очереди этой базы агента, на другом хосте они чужие.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from . import expiry
from .db import Db

_COLS = "seq, eid, kind, at, sent_at"


@dataclass(frozen=True)
class Row:
    """Отправленная строка: `seq` — номер строки очереди, `eid` — номер события, `kind` — его вид, `at` — момент
    события (как отдал агент), `sent_at` — момент отправки (ISO 8601 со смещением)."""
    seq: int
    eid: int
    kind: str
    at: str
    sent_at: str


def put(db: Db, row: Row) -> None:
    """Запомнить отправленную строку; прежняя запись того же номера строки заменяется (номер занят заново)."""
    with db.tx() as cur:
        cur.execute(f"INSERT INTO ui_sent ({_COLS}) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(seq) DO UPDATE SET eid = excluded.eid, kind = excluded.kind, at = excluded.at, "
                    "sent_at = excluded.sent_at", (row.seq, row.eid, row.kind, row.at, row.sent_at))


def drop(db: Db, seqs: Iterable[int]) -> None:
    """Снять записи после принятого исхода."""
    keys = [(int(s),) for s in seqs]
    if not keys:
        return
    with db.tx() as cur:
        cur.executemany("DELETE FROM ui_sent WHERE seq = ?", keys)


def known(db: Db, seq: int, eid: int, kind: str, at: str) -> bool:
    """Эта строка уже отправлена: совпали все четыре поля."""
    with db.read() as cur:
        row = cur.execute("SELECT 1 FROM ui_sent WHERE seq = ? AND eid = ? AND kind = ? AND at = ?",
                          (seq, eid, kind, at)).fetchone()
    return row is not None


def stale(db: Db, before: datetime, keep: Iterable[tuple[int, int, str, str]] = ()) -> list[Row]:
    """Записи, отправленные раньше `before`, которых нет среди `keep` (номер строки, номер события, вид, момент
    — то, что очередь всё ещё отдаёт): их исход уже назван или срок строки вышел. `before` отсекает записи,
    поставленные после того, как сверка спросила очередь. Нечитаемый момент отправки — запись старая."""
    alive = {(int(s), int(e), str(k), str(a)) for s, e, k, a in keep}
    with db.read() as cur:
        rows = [Row(int(r[0]), int(r[1]), str(r[2]), str(r[3]), str(r[4]))
                for r in cur.execute(f"SELECT {_COLS} FROM ui_sent ORDER BY seq").fetchall()]
    out: list[Row] = []
    for r in rows:
        if (r.seq, r.eid, r.kind, r.at) in alive:
            continue
        try:
            old = expiry.parse(r.sent_at) < before
        except ValueError:
            old = True
        if old:
            out.append(r)
    return out


__all__ = ["Row", "drop", "known", "put", "stale"]
