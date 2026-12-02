"""Журнал «отправлено, исход не назван»: строки очереди событий, которые уже ушли в Telegram, а подтверждение
агенту ещё не принято, — по паре (строка, чат).

Запись ставится после удачной отправки строки в чат и до вызова подтверждения; снимается после принятого исхода.
У строки с несколькими адресами запись — у каждого чата, куда она дошла: строка, дошедшая до одного чата, а до
другого ещё нет, на следующем круге уходит только во второй. Если процесс бота упал между отправкой и
подтверждением, строка придёт снова — по записям бот узнаёт её и не шлёт второй раз туда, где она уже есть.
Узнаёт по всем четырём полям строки (номер строки, номер события, вид, момент): после восстановления базы агента
тот же номер строки мог занять другое событие.

Текстов в журнале нет — только номера, вид, чат и моменты. В часть интерфейса резервной копии журнал не идёт: он
о строках очереди этой базы агента, на другом хосте они чужие.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from . import expiry
from .db import Db

_COLS = "seq, eid, kind, at, chat, sent_at"

# строка очереди: номер строки, номер события, вид, момент события (как отдал агент)
Key = tuple[int, int, str, str]


@dataclass(frozen=True)
class Row:
    """Строка, отправленная в чат: `seq` — номер строки очереди, `eid` — номер события, `kind` — его вид, `at` —
    момент события (как отдал агент), `chat` — чат, `sent_at` — момент отправки (ISO 8601 со смещением)."""
    seq: int
    eid: int
    kind: str
    at: str
    chat: int
    sent_at: str

    @property
    def key(self) -> Key:
        return (self.seq, self.eid, self.kind, self.at)


def put(db: Db, *rows: Row) -> None:
    """Запомнить отправленное одной транзакцией. Записи того же номера строки от другого события снимаются: номер
    занят заново, прежнее событие уже не придёт."""
    if not rows:
        return
    with db.tx() as cur:
        for r in rows:
            cur.execute("DELETE FROM ui_sent WHERE seq = ? AND NOT (eid = ? AND kind = ? AND at = ?)",
                        (r.seq, r.eid, r.kind, r.at))
            cur.execute(f"INSERT INTO ui_sent ({_COLS}) VALUES (?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(seq, chat) DO UPDATE SET eid = excluded.eid, kind = excluded.kind, "
                        "at = excluded.at, sent_at = excluded.sent_at",
                        (r.seq, r.eid, r.kind, r.at, r.chat, r.sent_at))


def drop(db: Db, seqs: Iterable[int]) -> None:
    """Снять записи строк (у всех чатов) после принятого исхода."""
    keys = [(int(s),) for s in seqs]
    if not keys:
        return
    with db.tx() as cur:
        cur.executemany("DELETE FROM ui_sent WHERE seq = ?", keys)


def chats(db: Db, keys: Iterable[Key]) -> dict[Key, frozenset[int]]:
    """Чаты, куда уже ушла каждая из строк (совпали все четыре поля), — одним чтением; не уходила — строки в
    ответе нет."""
    wanted = {(int(s), int(e), str(k), str(a)) for s, e, k, a in keys}
    if not wanted:
        return {}
    with db.read() as cur:
        found = cur.execute("SELECT seq, eid, kind, at, chat FROM ui_sent").fetchall()
    out: dict[Key, set[int]] = {}
    for seq, eid, kind, at, chat in found:
        key = (int(seq), int(eid), str(kind), str(at))
        if key in wanted:
            out.setdefault(key, set()).add(int(chat))
    return {k: frozenset(v) for k, v in out.items()}


def stale(db: Db, before: datetime, keep: Iterable[Key] = ()) -> list[Row]:
    """Записи, отправленные раньше `before`, чьих строк нет среди `keep` (то, что очередь всё ещё отдаёт): их
    исход уже назван или срок строки вышел. `before` отсекает записи, поставленные после того, как сверка спросила
    очередь. Нечитаемый момент отправки — запись старая."""
    alive = {(int(s), int(e), str(k), str(a)) for s, e, k, a in keep}
    with db.read() as cur:
        rows = [Row(int(r[0]), int(r[1]), str(r[2]), str(r[3]), int(r[4]), str(r[5]))
                for r in cur.execute(f"SELECT {_COLS} FROM ui_sent ORDER BY seq, chat").fetchall()]
    out: list[Row] = []
    for r in rows:
        if r.key in alive:
            continue
        try:
            old = expiry.parse(r.sent_at) < before
        except ValueError:
            old = True
        if old:
            out.append(r)
    return out


__all__ = ["Key", "Row", "chats", "drop", "put", "stale"]
