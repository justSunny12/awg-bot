"""counts.py — поток счётчиков: дельты опроса и операции держателя над счётчиками, пачки к отправке и их приём.

Трафик, трафик через шлюзы и последнее рукопожатие — измерения, а не решения: каждая сторона шлёт свои дельты,
получатель их складывает портом владельца счётчиков (`traffic`: журнал возит их, не зная колонок), эпоха их не
ограждает, хвоста у них не бывает. Пачка — свёртка строк `jrn_counts` ровно с `s0 + 1` по `s1` по месяцу и
устройству; номер пачки `bn` — счётчик пачек хоста (он и в открытом заголовке записи: номер строки выдавал бы второй
стороне, сколько раз устройства были активны). Получатель принимает номер больше последнего принятого от этого хоста
(`jrn_seen`) — повтор отбрасывается; отправитель держит одну неподтверждённую пачку и повторяет её той же (те же
строки), новую — только после подтверждения. Состояние пачек — в строке эпохи под `synchronous = FULL`: потеряй его
пропажа питания, повтор вышел бы другой пачкой под тем же номером, и получатель счёл бы её повтором. Хост — линия и
сторона («…:a» основа, «…:b» гостевой экземпляр): стороны меряют разные интерфейсы, их дельты не пересекаются.

Метка месяца строки — месяц последнего месячного сброса этой базы, а не календарь: дельта, снятая до сброса, у
получателя не ляжет в счётчики после его сброса (сброс бывает и не 1-го числа). Пачка с месяцем новее последнего
сброса получателя (событие сброса ещё не доехало) не применяется и не отмечается — отправитель повторит её позже;
строки — портом по месяцам (вызов на месяц): месяц старше месяца получателя порт кладёт в архив того месяца и в период,
нынешний — в счётчики. Порт пишет счётчики под отметкой применения: дельты, которые он при этом отметит журналу, —
не свои и второй стороне эхом не едут.

Дельты и операции держателя пишутся курсором вызывающего той же транзакцией, что запись владельца счётчиков: запись
счётчиков опросом триггер не отличит от сброса или сложения пары — эти события хранилище пишет само.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Final, Mapping, Sequence

from awgbot.agent.kernel import state as kstate
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.errors import WriteHeld
from awgbot.agent.reserve.journal.store._ctx import Ctx
from awgbot.agent.reserve.journal.store._rows import Rows
from awgbot.agent.reserve.journal.store.image import key_image
from awgbot.agent.reserve.journal.store.model import CntBatch, CntRow, CounterOp, Num
from awgbot.agent.reserve.journal.store.schema import COUNTS, EVENTS, META, SEEN
from awgbot.agent.reserve.journal.store.triggers import AT_NOW, CAPTURE_FROM
from awgbot.agent.traffic.model import Delta, Ym
from awgbot.proto.types import Bytes, Moment

# месяц последнего месячного сброса — ключ владельца счётчиков; журнал, оператор всей базы, его только читает
LAST_RESET: Final = "last_monthly_reset"

_CLOCK: Final = Clock()


def _month_now() -> str:
    """Календарный месяц по часам хоста — пока сброса не было ни разу."""
    return str(_CLOCK.moment())[:7]


def _hs(m: Moment | None) -> int | None:
    return None if m is None else int(_CLOCK.parse(str(m)).timestamp())


def _moment(hs: int | None) -> Moment | None:
    return None if hs is None else _CLOCK.moment(datetime.fromtimestamp(int(hs), tz=timezone.utc))


def reset_month(con: sqlite3.Cursor | sqlite3.Connection) -> str:
    """Месяц счётчиков этой базы — её последний сброс (как метит дельты отправитель)."""
    got = kstate.get(con, LAST_RESET)
    return str(got) if got else _month_now()


class CountsPart:
    def __init__(self, ctx: Ctx, rows: Rows) -> None:
        self._ctx: Final = ctx
        self._rows: Final = rows

    # ── держатель: дельты и операции той же транзакцией ──────────────────────
    def note(self, cur: sqlite3.Cursor, rows: Sequence[Delta]) -> None:
        if not rows:
            return
        month = f"COALESCE({kstate.value_sql(LAST_RESET)}, ?)"
        cur.executemany(f"INSERT INTO {COUNTS} (month, device_id, rx, tx, rf_rx, rf_tx, hs) SELECT {month}, ?, ?, ?, "
                        f"?, ?, ? {CAPTURE_FROM}",
                        [(_month_now(), int(d.device), int(d.rx), int(d.tx), int(d.rf_rx), int(d.rf_tx),
                          _hs(d.handshake)) for d in rows])

    def op(self, cur: sqlite3.Cursor, op: CounterOp, args: Mapping[str, int | str]) -> None:
        """Сброс месяца, сброс периода, сложение пары — решения держателя: у следующего вне применения — отказ, у
        держателя при журнале — событие той же транзакцией."""
        got = cur.execute(f"SELECT role, applying FROM {META} WHERE id = 1").fetchone()
        if got is not None and got[0] != "holder" and not got[1]:
            raise WriteHeld()
        cur.execute(f"INSERT INTO {EVENTS} (e, t, op, k, at) SELECT m.epoch, ?, ?, ?, {AT_NOW} {CAPTURE_FROM}",
                    (self._rows.counted, op, key_image(dict(args))))

    # ── пачки к отправке ─────────────────────────────────────────────────────
    def _meta(self) -> tuple[int, int, int, int]:
        got = self._ctx.kernel.conn().execute(f"SELECT cnt_bn, cnt_ack, cnt_s0, cnt_s1 FROM {META} WHERE id = 1"
                                              ).fetchone()
        return (int(got[0]), int(got[1]), int(got[2]), int(got[3])) if got is not None else (0, 0, 0, 0)

    def _set(self, **fields: int) -> None:
        with self._ctx.full() as cur:
            cur.execute(f"INSERT OR IGNORE INTO {META} (id) VALUES (1)")
            sets = ", ".join(f"{k} = ?" for k in fields)
            cur.execute(f"UPDATE {META} SET {sets} WHERE id = 1", tuple(fields.values()))
            self._ctx.counters_only()

    def _fold(self, host: str, after: int, upto: int | None = None, bn: int = 0) -> CntBatch | None:
        """Свёртка своих дельт с номером строки больше `after` (и не больше `upto`); нечего — `None`."""
        sql, args = f"SELECT s, month, device_id, rx, tx, rf_rx, rf_tx, hs FROM {COUNTS} WHERE s > ?", [int(after)]
        if upto is not None:
            sql, args = sql + " AND s <= ?", args + [int(upto)]
        rows = self._ctx.kernel.conn().execute(sql + " ORDER BY s", args).fetchall()
        if not rows:
            return None
        acc: dict[tuple[str, int], list[int | None]] = {}
        for _s, month, dev, rx, tx, rf_rx, rf_tx, hs in rows:
            one = acc.setdefault((str(month), int(dev)), [0, 0, 0, 0, None])
            for n, v in enumerate((rx, tx, rf_rx, rf_tx)):
                one[n] = int(one[n] or 0) + int(v)
            if hs is not None and (one[4] is None or int(hs) > int(one[4])):
                one[4] = int(hs)
        out = tuple(CntRow(month=m, device=d, rx=int(v[0] or 0), tx=int(v[1] or 0), rf_rx=int(v[2] or 0),
                           rf_tx=int(v[3] or 0), hs=v[4]) for (m, d), v in acc.items())
        return CntBatch(host=host, bn=int(bn), s0=int(after), s1=int(rows[-1][0]), rows=out)

    def out(self, host: str) -> CntBatch | None:
        bn, ack, s0, s1 = self._meta()
        if bn > ack:
            b = self._fold(host, s0, s1, bn=bn)
            if b is not None:
                return b
            self._set(cnt_ack=bn)                         # строк пачки нет (сняты снимком) — подтверждена
        b = self._fold(host, s1, bn=bn + 1)
        if b is None:
            return None
        self._set(cnt_bn=b.bn, cnt_s0=b.s0, cnt_s1=b.s1)
        return b

    def acked(self, bn: Num) -> bool:
        cbn, ack, _s0, s1 = self._meta()
        if int(bn) != cbn or cbn <= ack:
            return False
        with self._ctx.tx() as cur:
            cur.execute(f"DELETE FROM {COUNTS} WHERE s <= ?", (s1,))
            self._ctx.counters_only()
        self._set(cnt_ack=cbn)
        return True

    def cover(self, cs: Num, cb: Num) -> None:
        cbn, _ack, _s0, s1 = self._meta()
        with self._ctx.tx() as cur:
            cur.execute(f"DELETE FROM {COUNTS} WHERE s <= ?", (int(cs),))
            self._ctx.counters_only()
        fields = {"cnt_s1": max(s1, int(cs))}
        if cbn <= int(cb):
            fields["cnt_ack"] = cbn
        self._set(**fields)

    def lift(self, bn: Num) -> None:
        """Счёт от номера получателя; строки неподтверждённой пачки уйдут следующей."""
        cbn, ack, s0, s1 = self._meta()
        if int(bn) <= cbn:
            return
        self._set(cnt_bn=int(bn), cnt_ack=int(bn), cnt_s1=s0 if cbn > ack else s1)

    def bn(self) -> Num:
        return self._meta()[0]

    # ── приём пачки второй стороны ───────────────────────────────────────────
    def apply(self, batch: CntBatch) -> bool | None:
        con = self._ctx.kernel.conn()
        month = reset_month(con)
        if any(r.month > month for r in batch.rows):
            return None
        if self._seen(con, batch) is not None:
            return False                                  # сначала чтение: повтор не открывает запись
        with self._ctx.tx(immediate=True) as cur:
            got = self.apply_in(cur, batch, month)
            if got:
                self._ctx.counters_only()
        return got

    @staticmethod
    def _seen(con: sqlite3.Cursor | sqlite3.Connection, batch: CntBatch) -> int | None:
        """Принятый номер пачек этого хоста, если пачка — повтор; иначе `None`."""
        got = con.execute(f"SELECT s FROM {SEEN} WHERE host = ?", (batch.host,)).fetchone()
        return int(got[0]) if got is not None and int(got[0]) >= int(batch.bn) else None

    def apply_in(self, cur: sqlite3.Cursor, batch: CntBatch, month: str) -> bool | None:
        """Пачка в транзакции вызывающего (процесс открытия — та же, что база гостя): `False` — повтор, `None` —
        месяц пачки новее месяца счётчиков получателя."""
        if any(r.month > month for r in batch.rows):
            return None
        if self._seen(cur, batch) is not None:
            return False
        by_month: dict[str, list[Delta]] = {}
        for r in batch.rows:
            if r.device > 0:
                by_month.setdefault(str(r.month), []).append(
                    Delta(device=int(r.device), rx=Bytes(r.rx), tx=Bytes(r.tx), rf_rx=Bytes(r.rf_rx),
                          rf_tx=Bytes(r.rf_tx), handshake=_moment(r.hs)))
        if by_month:
            got = cur.execute(f"SELECT applying FROM {META} WHERE id = 1").fetchone()
            was = int(got[0]) if got is not None else 0
            cur.execute(f"UPDATE {META} SET applying = 1 WHERE id = 1")
            for m in sorted(by_month):
                self._ctx.counters.deltas_apply(by_month[m], Ym(m))
            cur.execute(f"UPDATE {META} SET applying = ? WHERE id = 1", (was,))
        cur.execute(f"INSERT INTO {SEEN} (host, s) VALUES (?, ?) ON CONFLICT(host) DO UPDATE SET s = excluded.s",
                    (batch.host, int(batch.bn)))
        return True


__all__ = ["CountsPart", "LAST_RESET", "reset_month"]
