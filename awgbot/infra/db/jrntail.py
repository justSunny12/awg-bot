"""jrntail.py — хвост старой эпохи журнала данных в базе (jrn_tail): отложенный до точки
расхождения (`hold`), откаченный к отправке (`wait`) и хвост из открытия по журналу
(`open`), откат и возврат закрытых ключей, перенос хвоста поверх базы (util/rsvjrn).

Хвост из открытия лежит под своим состоянием и под своими ключами строк: номер записи
гостя плюс TAIL_OPEN_KEY (util/rsvjrn/opener). Ключ строки таблицы — номер, а уступка
эпохи кладёт свои события в ту же таблицу по их номерам (`_jrn_meta_set`), и номера
новой эпохи совпадают с номерами записей хвоста из открытия: под общими ключами уступка
заменила бы их. Читатели видят номер записи как есть (`jrn_tail_rows`)."""

from __future__ import annotations

from awgbot.agent.kernel import state as _state
from awgbot.util.rsvjrn.opener import TAIL_OPEN_KEY

_ROW = "CASE WHEN state = 'open' THEN i - {k} ELSE i END".format(k=TAIL_OPEN_KEY)


class JrnTailMixin:

    def jrn_tail_held(self) -> bool:
        """Хвост отложен: точка расхождения ещё не известна."""
        return bool(self._connection().execute("SELECT 1 FROM jrn_tail WHERE state = 'hold' LIMIT 1").fetchone())

    @staticmethod
    def _tail_keys_load(c) -> dict:
        """Отложенные закрытые ключи устройств хвоста (`rsv_tail_keys`): открытый → закрытый."""
        import json
        raw = _state.get(c, "rsv_tail_keys")
        try:
            keys = json.loads(raw) if raw else {}
        except ValueError:
            keys = {}
        return keys if isinstance(keys, dict) else {}

    def _jrn_keys_stash(self, c, events: list) -> None:
        """Закрытые ключи устройств, которые откат удалит (вставки хвоста): держатель вернёт
        устройство без ключа (его у бота на резерве нет) — ключ ждёт тут (rsv_tail_keys)."""
        import json
        keys = {}
        for ev in events:
            if ev.t == "devices" and ev.op == "I" and ev.k.get("id") is not None:
                row = c.execute("SELECT public_key, private_key FROM devices WHERE id = ?", (ev.k["id"],)).fetchone()
                if row is not None and row[0] and row[1]:
                    keys[str(row[0])] = str(row[1])
        if not keys:
            return
        _state.put(c, "rsv_tail_keys", json.dumps({**self._tail_keys_load(c), **keys}))

    def jrn_keys_restore(self) -> int:
        """Устройства из отложенных ключей вернулись событиями держателя без закрытого ключа —
        ключ на место (под applying: у следующего запись секрета иначе запрещена)."""
        import json
        keys = self._tail_keys_load(self._connection())
        if not keys:
            return 0
        n = 0
        with self._tx() as c:
            c.execute("UPDATE jrn_meta SET applying = 1 WHERE id = 1")
            try:
                for pub, priv in list(keys.items()):
                    cur = c.execute("UPDATE devices SET private_key = ? WHERE public_key = ? AND "
                                    "(private_key IS NULL OR private_key = '')", (priv, pub))
                    if cur.rowcount:
                        n += 1
                        keys.pop(pub)
            finally:
                c.execute("UPDATE jrn_meta SET applying = 0 WHERE id = 1")
            _state.put(c, "rsv_tail_keys", json.dumps(keys) if keys else "")
            self._tx_note(self._TX_COUNTERS)
        return n

    def jrn_tail_finalize(self, fork: int) -> int:
        """Точка расхождения известна (fork — последний номер, который есть у держателя): события
        хвоста по fork у него есть — прочь из хвоста, в базе остаются; после — откатить в базе
        (rsvjrn.apply.undo под applying = 1, база — на точке расхождения) и отдать к отправке
        (state wait). Применённое (`applied`) поднимается до fork, если было ниже; выше — не
        опускается: события держателя после fork могли уже лечь (jrn_adopt_epoch, пачки до
        этой подготовки). Одной транзакцией. Число откаченных."""
        with self._tx() as c:
            n = self._tail_finalize_in(c, int(fork))
            self._tx_note(self._TX_COUNTERS)
        self._tail_finalized_log(int(fork), n)
        return n

    def _tail_finalize_in(self, c, fork: int) -> int:
        """Тело `jrn_tail_finalize` в транзакции вызывающего (и возврата права записи гостю:
        jrn_rearm — откат хвоста и смена эпохи одной транзакцией)."""
        import logging
        from awgbot.util.rsvjrn.apply import Event, undo
        c.execute("DELETE FROM jrn_tail WHERE state = 'hold' AND i <= ?", (fork,))
        rows = c.execute("SELECT i, e, t, op, k, c, o, at FROM jrn_tail WHERE state = 'hold' ORDER BY i").fetchall()
        if rows:
            events = [Event.from_row(tuple(r)) for r in rows]
            self._jrn_keys_stash(c, events)
            c.execute("UPDATE jrn_meta SET applying = 1 WHERE id = 1")
            try:
                lost = undo(c.connection, events)
            finally:
                c.execute("UPDATE jrn_meta SET applying = 0 WHERE id = 1")
            for ev, why in lost:
                logging.getLogger("awgbot.db").warning("журнал: событие хвоста %s (%s %s) не откатилось: %s", ev.i,
                                                       ev.op, ev.t, why)
            c.execute("UPDATE jrn_tail SET state = 'wait' WHERE state = 'hold'")
        c.execute("UPDATE jrn_meta SET applied = ? WHERE id = 1 AND applied < ?", (fork, fork))
        return len(rows)

    @staticmethod
    def _tail_finalized_log(fork: int, n: int) -> None:
        if n:
            import logging
            logging.getLogger("awgbot.db").warning("журнал: хвост старой эпохи после %s — %d событий откачено, уйдут "
                                                   "держателю", fork, n)

    def jrn_tail_rows(self, states: tuple[str, ...] = ("wait",)) -> list:
        """События хвоста (свои, после точки расхождения) — по порядку номеров: `wait` — откачены,
        к отправке; `hold` — отложены до точки расхождения; `open` — хвост из открытия по журналу
        (переносит гость сам). Номер — записи, а не ключ строки (шапка)."""
        from awgbot.util.rsvjrn.apply import Event
        marks = ", ".join("?" for _ in states)
        rows = self._connection().execute(f"SELECT {_ROW} AS n, e, t, op, k, c, o, at FROM jrn_tail "
                                          f"WHERE state IN ({marks}) ORDER BY state, n", tuple(states)).fetchall()
        return sorted((Event.from_row(tuple(r)) for r in rows), key=lambda ev: ev.i)

    def jrn_tail_drop_held(self) -> None:
        """Отложенный хвост (точки не было) — прочь: правки так и остались в базе."""
        with self._tx() as c:
            c.execute("DELETE FROM jrn_tail WHERE state = 'hold'")
            self._tx_note(self._TX_COUNTERS)

    def jrn_tail_drop(self, state: str = "wait", numbers: list[int] | None = None) -> None:
        """Хвост в этом состоянии — прочь (только записи с этими номерами, если названы): хвост
        другого состояния, положенный рядом (уступка, хвост из открытия), остаётся."""
        with self._tx() as c:
            self.jrn_tail_drop_in(c, state, numbers)
            self._tx_note(self._TX_COUNTERS)

    @staticmethod
    def jrn_tail_drop_in(c, state: str, numbers: list[int] | None = None) -> int:
        """То же в транзакции вызывающего (перенос своего хвоста: снятие — той же транзакцией,
        что и перенос). Число снятых."""
        if numbers is None:
            return int(c.execute("DELETE FROM jrn_tail WHERE state = ?", (state,)).rowcount)
        n = 0
        for i in numbers:
            n += int(c.execute(f"DELETE FROM jrn_tail WHERE state = ? AND {_ROW} = ?", (state, int(i))).rowcount)
        return n

    def jrn_rebase(self, events: list, before_commit=None, *, sender=None):
        """Хвост второй стороны — поверх моей базы (держатель): rsvjrn.rebase обычным
        соединением — перенесённое захватывается событиями моей эпохи."""
        from awgbot.agent import access_cache
        from awgbot.util.rsvjrn import rebase
        conn = self._connection()
        if conn.in_transaction:
            conn.commit()
        res = rebase.rebase(conn, events, before_commit=before_commit, sender=sender)
        self._hot_state_drop()                          # коммит мимо _tx: перенесённое пишет и состояние переезда
        access_cache.invalidate_all()
        return res
