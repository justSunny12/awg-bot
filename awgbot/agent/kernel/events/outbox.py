"""outbox.py — очередь событий в таблице `ev_outbox`: весь её SQL.

Таблица — местная: в резервную копию она не идёт. Событие ждёт
подтверждения подписчика или срока; подтверждённые и снятые строки остаются на срок хранения — по
ним команда терминала показывает последние события. Правило «один раз» (`dedup`) держит только
ждущая строка (не снята, срок не вышел) и строка с долгом действия: долгой памяти «уже сказано» у
очереди нет — её держит владелец.

Долг (`owed`): исход строки принят, а действие владельца по нему отказало — строка помечена, такт писем
повторяет действие, пока оно не исполнится. Уборка строку с долгом не трогает.

Транзакции — ядра: запись события ложится в транзакцию действия, которое его выпустило (откат
действия — события нет). Чтения только читают: вышедшие по сроку строки отбрасывает читатель, снимает
такт (`expire`).

Отметка письма — в два шага в одном столбце `mailed`: занятие перед отправкой — меткой жизни процесса
(`CLAIM` + метка), итог после отправки — моментом письма. Занятие читателям не видно (`Row.mailed`
пуст): письмо ещё не ушло. Письмо не ушло — занятие остаётся: повтор той же жизнью процесса берёт его без
записи. Занятие ждущей строки, оставшееся от прежней жизни процесса, снимается (`unclaim_others`): письмо,
которое могло не уйти, лучше повторить, чем потерять; у строки, которая уже не ждёт, занятие остаётся как есть —
письма по ней не будет, а читателям оно не видно.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Final, Iterable, Sequence, cast

from ..db import Kernel
from . import Row
from .items import ACKED, EXPIRED, FAILED, NEW, REPLACED, State, To, Urgency, pid_of, to_of

# доставленная строка открытого обновляемого сообщения: последняя по своему ключу `live` у своего адресата и не
# закрывающая — уборка её не трогает (алиас строки — `o`; один параметр — состояние «доставлено»)
_LIVE_OPEN: Final = ("(o.state = ? AND o.live != '' AND o.live_end = 0 AND NOT EXISTS (SELECT 1 FROM ev_outbox n "
                     "WHERE n.live = o.live AND n.role = o.role AND n.pid = o.pid AND n.seq > o.seq))")
_COLS: Final = ("seq, eid, at, kind, variant, role, pid, urgency, fields, thread, until, state, acked_by, "
                "mailed, flaw, actions, live, live_end, src, got")
CRITICAL: Final = "critical"
CLAIM: Final = "claim:"                  # начало отметки «письмо занято, ещё не ушло» — с меткой жизни процесса


def _row(r: sqlite3.Row | tuple[object, ...]) -> Row:
    (seq, eid, at, kind, variant, role, pid, urgency, fields, thread, until, state, acked_by, mailed, flaw,
     actions, live, live_end, src, got) = r
    mailed = "" if str(mailed).startswith(CLAIM) else mailed
    return Row(seq=int(str(seq)), eid=int(str(eid)), at=str(at), kind=str(kind), variant=str(variant),
               to=to_of(str(role), int(str(pid))), urgency=cast(Urgency, str(urgency)),
               fields=json.loads(str(fields)), thread=str(thread), until=str(until), state=cast(State, str(state)),
               acked_by=str(acked_by), mailed=str(mailed), flaw=str(flaw), actions=tuple(json.loads(str(actions))),
               live=str(live), live_end=bool(live_end), src=int(str(src)), got=str(got))


class Outbox:
    """Хранилище очереди событий. `owner` — имя модуля, под которым идут записи очереди (подписчики
    коммита будят такты, названные им в `wake`); ядро имён модулей не знает — его называет сборка."""

    def __init__(self, kernel: Kernel, owner: str = "") -> None:
        self._kernel: Final = kernel
        self._owner: Final = owner

    # ── запись ───────────────────────────────────────────────────────────────

    def put(self, *, at: str, kind: str, variant: str, urgency: str, fields: str, thread: str, dedup: str,
            until: str, flaw: str, to: Sequence[To], actions: Sequence[str] = (), live: str = "",
            live_end: bool = False, src: int = 0, src_key: str = "", got: str = "",
            mailed: str = "") -> tuple[int, ...]:
        """Строка на адресата, общий номер события — номер первой строки. Ответ — номера строк. `src`, `src_key`,
        `got` — строка источника (`known`); `mailed` — письмо по событию уже ушло (у источника) — этим моментом."""
        seqs: list[int] = []
        with self._kernel.tx(owner=self._owner) as cur:
            eid = 0
            for one in to:
                cur.execute("INSERT INTO ev_outbox (eid, at, kind, variant, role, pid, urgency, fields, thread, "
                            "dedup, until, flaw, actions, live, live_end, src, src_key, got, mailed) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (eid, at, kind, variant, one.role, pid_of(one), urgency, fields, thread, dedup,
                             until, flaw, json.dumps(list(actions)), live, int(live_end), int(src), src_key, got,
                             mailed))
                seq = int(cur.lastrowid or 0)
                if not eid:
                    eid = seq
                    cur.execute("UPDATE ev_outbox SET eid = ? WHERE seq = ?", (eid, seq))
                seqs.append(seq)
        return tuple(seqs)

    def known(self, src: int, key: str) -> bool:
        """Строка источника `src` с ключом повтора `key` уже лежит (в любом состоянии, пока её не убрала уборка).
        Условие частичного индекса (`src != 0`) повторено в запросе буквально: иначе SQLite индекс не берёт и читает
        всю таблицу под замком записи (`src > 0` — тоже не берёт)."""
        return self._kernel.conn().execute(
            "SELECT 1 FROM ev_outbox WHERE src != 0 AND src = ? AND src_key = ? LIMIT 1",
            (int(src), key)).fetchone() is not None

    def held(self, src: int, now: str, since: str) -> int:
        """Сколько строк на счету источника `src`: принятые позже `since` в любом состоянии и ждущие (не снято, срок
        к `now` не вышел). Условие частичного индекса (`src != 0`) повторено буквально — как у `known`."""
        row = self._kernel.conn().execute(
            "SELECT COUNT(*) FROM ev_outbox WHERE src != 0 AND src = ? "
            "AND (got > ? OR (state = ? AND (until = '' OR until > ?)))",
            (int(src), since, NEW, now)).fetchone()
        return int(row[0])

    def said(self, kind: str, dedup: str, to: To, now: str, src: int = 0) -> bool:
        """Событие с этим ключом «один раз» от источника `src` (0 — эта установка) этому адресату ждёт (не снято,
        срок к `now` не вышел) или за ним долг действия: ключ «один раз» сравнивается в пространстве источника.
        Строка, чей срок вышел, но такт её ещё не снял, ключ не держит — так её судят и чтения. Условие частичного
        индекса (`dedup != ''`) повторено буквально — как у `known`; вызывающие зовут с непустым ключом."""
        return self._kernel.conn().execute(
            "SELECT 1 FROM ev_outbox WHERE dedup != '' AND kind = ? AND dedup = ? AND src = ? AND role = ? AND pid = ? "
            "AND ((state = ? AND (until = '' OR until > ?)) OR owed = 1) LIMIT 1",
            (kind, dedup, int(src), to.role, pid_of(to), NEW, now)).fetchone() is not None

    def replace(self, thread: str, to: To) -> int:
        """Ждущие несрочные события нити у адресата — вытеснены свежим словом; срочное снимает только отбой
        нити (`withdraw`)."""
        with self._kernel.tx(owner=self._owner) as cur:
            cur.execute("UPDATE ev_outbox SET state = ? WHERE state = ? AND thread = ? AND role = ? AND pid = ? "
                        "AND urgency != ?", (REPLACED, NEW, thread, to.role, pid_of(to), CRITICAL))
            return int(cur.rowcount)

    def withdraw(self, thread: str, to: To | None = None) -> int:
        """Ждущие события нити — сняты (вытеснены): говорить стало не о чем. `to` — только у этого
        адресата; не назван — у всех."""
        sql = "UPDATE ev_outbox SET state = ? WHERE state = ? AND thread = ?"
        args: list[object] = [REPLACED, NEW, thread]
        if to is not None:
            sql += " AND role = ? AND pid = ?"
            args += [to.role, pid_of(to)]
        with self._kernel.tx(owner=self._owner) as cur:
            cur.execute(sql, args)
            return int(cur.rowcount)

    def forget(self, src: int) -> int:
        """Ждущие строки источника `src` — сняты (вытеснены): источника больше нет. Не ждущие и их ключи повтора
        остаются на срок хранения."""
        with self._kernel.tx(owner=self._owner) as cur:
            cur.execute("UPDATE ev_outbox SET state = ? WHERE state = ? AND src = ?", (REPLACED, NEW, int(src)))
            return int(cur.rowcount)

    def expire(self, now: str) -> int:
        """Ждущие события, чей срок вышел, — сняты (такт ядра). Сначала чтение: такт, которому снимать
        нечего, не берёт замок записи."""
        where = "state = ? AND until != '' AND until <= ?"
        if self._kernel.conn().execute(f"SELECT 1 FROM ev_outbox WHERE {where} LIMIT 1", (NEW, now)).fetchone() is None:
            return 0
        with self._kernel.tx(owner=self._owner) as cur:
            cur.execute(f"UPDATE ev_outbox SET state = ? WHERE {where}", (EXPIRED, NEW, now))
            return int(cur.rowcount)

    def ack(self, seq: int, channel: str, now: str, *, owed: bool = False) -> Row | None:
        """Подтвердить ждущую строку; `owed` — с долгом действия. Ответ — она же до подтверждения, `None` — не
        ждала."""
        with self._kernel.tx(immediate=True, owner=self._owner) as cur:
            row = cur.execute(f"SELECT {_COLS} FROM ev_outbox WHERE seq = ? AND state = ?", (int(seq), NEW)).fetchone()
            if row is None:
                return None
            cur.execute("UPDATE ev_outbox SET state = ?, acked_by = ?, acked_at = ?, owed = ? WHERE seq = ?",
                        (ACKED, channel, now, int(owed), int(seq)))
            return _row(row)

    def fail(self, seq: int, channel: str, now: str, *, owed: bool = False) -> bool:
        """Адресату в канале не доставить: ждущая строка снята; `owed` — с долгом действия."""
        with self._kernel.tx(owner=self._owner) as cur:
            cur.execute("UPDATE ev_outbox SET state = ?, acked_by = ?, acked_at = ?, owed = ? "
                        "WHERE seq = ? AND state = ?", (FAILED, channel, now, int(owed), int(seq), NEW))
            return int(cur.rowcount) > 0

    def owed(self) -> list[Row]:
        """Строки с долгом действия по порядку; только чтение — такт без долгов замок записи не берёт."""
        rows = self._kernel.conn().execute(f"SELECT {_COLS} FROM ev_outbox WHERE owed = 1 ORDER BY seq").fetchall()
        return [_row(r) for r in rows]

    def paid(self, seq: int) -> None:
        """Долг строки закрыт: действие исполнено или исполнять его больше нечем."""
        with self._kernel.tx(owner=self._owner) as cur:
            cur.execute("UPDATE ev_outbox SET owed = 0 WHERE seq = ?", (int(seq),))

    def mail_claim(self, seq: int, claim: str) -> Row | None:
        """Занять письмо по ждущему событию: занятие `claim` (`CLAIM` + метка жизни процесса) ставится
        до отправки, чтобы два такта не написали дважды. Занятие той же жизни (прошлое письмо не ушло) —
        снова её, без записи: неушедшее письмо не стоит коммита на каждый повтор; два потока одной жизни
        на одно письмо не пускает вызывающий. Ответ — строка; `None` — не ждёт или письмо занято другой
        жизнью процесса либо ушло."""
        sql = f"SELECT mailed, {_COLS} FROM ev_outbox WHERE seq = ? AND state = ? AND mailed IN ('', ?)"
        args = (int(seq), NEW, claim)
        row = self._kernel.conn().execute(sql, args).fetchone()
        if row is not None and row[0] == claim:
            return _row(tuple(row)[1:])
        with self._kernel.tx(immediate=True, owner=self._owner) as cur:
            row = cur.execute(sql, args).fetchone()
            if row is None:
                return None
            if row[0] != claim:
                cur.execute("UPDATE ev_outbox SET mailed = ? WHERE seq = ?", (claim, int(seq)))
            return _row(tuple(row)[1:])

    def mail_done(self, seq: int, claim: str, now: str) -> None:
        """Письмо ушло: своё занятие — итоговой отметкой (моментом письма)."""
        with self._kernel.tx(owner=self._owner) as cur:
            cur.execute("UPDATE ev_outbox SET mailed = ? WHERE seq = ? AND mailed = ?", (now, int(seq), claim))

    def unclaim_others(self, claim: str) -> int:
        """Занятия писем ждущих строк не этой жизни процесса — прочь (письмо не ушло либо процесс остановился
        между занятием и итогом). Сначала чтение: старт без таких занятий не берёт замок записи. Ответ — сколько
        снято."""
        where = "state = ? AND substr(mailed, 1, ?) = ? AND mailed != ?"
        args = (NEW, len(CLAIM), CLAIM, claim)
        if self._kernel.conn().execute(f"SELECT 1 FROM ev_outbox WHERE {where} LIMIT 1", args).fetchone() is None:
            return 0
        with self._kernel.tx(owner=self._owner) as cur:
            cur.execute(f"UPDATE ev_outbox SET mailed = '' WHERE {where}", args)
            return int(cur.rowcount)

    # ── чтение ───────────────────────────────────────────────────────────────

    def waiting(self, now: str = "", roles: Iterable[str] | None = None, kinds: Sequence[str] = ()) -> list[Row]:
        """Ждущие события по порядку; `now` — без вышедших по сроку к этому моменту (пусто — все);
        `roles` — только этим ролям; `kinds` — только этим событиям."""
        sql = f"SELECT {_COLS} FROM ev_outbox WHERE state = ?"
        args: list[object] = [NEW]
        if now:
            sql += " AND (until = '' OR until > ?)"
            args.append(now)
        for column, values in (("role", roles), ("kind", kinds if kinds else None)):
            if values is None:
                continue
            names = sorted(set(values))
            if not names:
                return []
            sql += f" AND {column} IN (" + ", ".join("?" for _ in names) + ")"
            args += names
        rows = self._kernel.conn().execute(sql + " ORDER BY seq", args).fetchall()
        return [_row(r) for r in rows]

    def get(self, seq: int) -> Row | None:
        row = self._kernel.conn().execute(f"SELECT {_COLS} FROM ev_outbox WHERE seq = ?", (int(seq),)).fetchone()
        return None if row is None else _row(row)

    def recent(self, last: int, prefix: str = "", before: int = 0) -> list[Row]:
        """Последние `last` строк в порядке выпуска; `prefix` — начало имени события (область);
        `before` — только строки с номером меньше (страница вглубь; 0 — с конца)."""
        like = prefix.replace("\\", "").replace("%", "").replace("_", "\\_") + "%"
        sql = f"SELECT {_COLS} FROM ev_outbox WHERE kind LIKE ? ESCAPE '\\'"
        args: list[object] = [like]
        if before > 0:
            sql += " AND seq < ?"
            args.append(int(before))
        rows = self._kernel.conn().execute(sql + " ORDER BY seq DESC LIMIT ?", (*args, max(0, int(last)))).fetchall()
        return [_row(r) for r in reversed(rows)]

    # ── уборка ───────────────────────────────────────────────────────────────

    def purge(self, before: str, keep: int, batch: int) -> int:
        """Строки, которые уже не ждут: старше `before` — прочь (строка источника — по моменту приёма, если он
        позже момента события: вместе со строкой уходит её ключ повтора); сверх `keep` последних — тоже.
        Ждущие не трогаются: их снимает срок жизни или подтверждение; строка с долгом действия — тоже: долг
        переживает срок хранения, пока действие не исполнится. Не трогается и доставленная
        строка открытого обновляемого сообщения — последняя по своему ключу `live` у своего адресата
        и не закрывающая (`live_end`): сообщение ещё висит у человека, и следующему событию того же
        ключа (закрытию, обновлению) и владельцу, который по очереди узнаёт «о чём уже сказано»,
        нужна его строка, сколько бы она ни прожила; в потолок `keep` такие строки не входят. Пачками
        по `batch`, каждая — своей транзакцией (замок записи не держится на всю уборку), пока строки
        есть. Ответ — сколько убрано."""
        size = max(1, int(batch))
        gone = 0
        while True:
            with self._kernel.tx(owner=self._owner) as cur:
                cur.execute("DELETE FROM ev_outbox WHERE seq IN (SELECT o.seq FROM ev_outbox o WHERE o.state != ? "
                            f"AND o.owed = 0 AND max(o.at, o.got) < ? AND NOT {_LIVE_OPEN} LIMIT ?)",
                            (NEW, before, ACKED, size))
                aged = int(cur.rowcount)
                cur.execute("DELETE FROM ev_outbox WHERE seq IN (SELECT o.seq FROM ev_outbox o WHERE o.state != ? "
                            f"AND o.owed = 0 AND NOT {_LIVE_OPEN} ORDER BY o.seq DESC LIMIT ? OFFSET ?)",
                            (NEW, ACKED, size, max(0, int(keep))))
                over = int(cur.rowcount)
            gone += aged + over
            if aged < size and over < size:
                return gone
