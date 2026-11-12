"""jrn.py — журнал данных резерва в базе: эпоха линии и переходы роли (jrn_meta),
свои события (jrn_events) и подтверждения, пачки счётчиков (jrn_counts, jrn_seen),
отложенный хвост старой эпохи (jrn_tail) с откатом и возвратом закрытых ключей,
моменты подтверждённых решений (jrn_moments), применение событий держателя и
перенос хвоста (util/rsvjrn)."""

from __future__ import annotations

import contextlib

from awgbot.agent.kernel import state as _state
from awgbot.util.rsvjrn import moments
from awgbot.util.timeutil import now_iso as _now_iso

_COLS = ("epoch", "holder", "role", "changed_at", "why", "capture", "applied", "acked", "fork_i")
_EMPTY = {"epoch": 0, "holder": "self", "role": "holder", "changed_at": "", "why": "", "capture": 0, "applied": 0,
          "acked": 0, "fork_i": 0}


class JrnMixin:

    @contextlib.contextmanager
    def _full_sync(self):
        """Транзакция под `synchronous = FULL` (переход эпохи, состояние пачек счётчиков):
        потерять её при пропаже питания нельзя; после — снова NORMAL."""
        conn = self._connection()
        conn.execute("PRAGMA synchronous = FULL")
        try:
            with self._tx() as c:
                yield c
        finally:
            conn.execute("PRAGMA synchronous = NORMAL")

    def jrn_meta(self) -> dict:
        row = self._connection().execute("SELECT " + ", ".join(_COLS) + " FROM jrn_meta WHERE id = 1").fetchone()
        if row is None:
            return dict(_EMPTY)
        return dict(zip(_COLS, row))

    def jrn_following(self) -> bool:
        return self.jrn_meta()["role"] != "holder"

    def jrn_line(self) -> str:
        """Линия данных этой базы (db_line) — ей помечены события и пачки."""
        return str(self.get_state("db_line") or "")

    def jrn_pass(self, *, holder: str, role: str, why: str, fork_i: int | None = None,
                 epoch: int | None = None, keep_own: bool = False) -> dict | None:
        """Передача права записи: эпоха + 1, держатель и роль. Уже так — None.
        Коммит с synchronous = FULL: переход редок, а потерять его при пропаже
        питания нельзя — на диске осталась бы прежняя роль."""
        cur_meta = self.jrn_meta()
        if cur_meta["holder"] == holder and cur_meta["role"] == role and (epoch is None or cur_meta["epoch"] >= epoch):
            return None
        new_e = max(int(cur_meta["epoch"]) + 1, int(epoch or 0))
        fork = self.jrn_last_i() if fork_i is None else int(fork_i)
        return self._jrn_meta_set(why, keep_own=keep_own, epoch=new_e, holder=holder, role=role, fork_i=fork)

    def jrn_hand_over(self, *, why: str) -> dict | None:
        """Передача бота кнопкой: если все свои события этой эпохи подтверждены резервом —
        эпоха + 1 второй стороне, здесь следование, точка расхождения — подтверждённое;
        проверка и переход — одной транзакцией (решение из другого потока не вклинится).
        Не всё подтверждено — None."""
        with self._full_sync() as c:
            c.execute("UPDATE jrn_meta SET why = why WHERE id = 1")      # замок писателя — до проверки
            row = c.execute("SELECT epoch, acked FROM jrn_meta WHERE id = 1").fetchone()
            if row is None:
                return None
            epoch, acked = int(row[0]), int(row[1])
            if c.execute("SELECT 1 FROM jrn_events WHERE e = ? AND i > ? LIMIT 1", (epoch, acked)).fetchone():
                return None
            c.execute("UPDATE jrn_meta SET epoch = ?, holder = 'peer', role = 'follower', fork_i = ?, applied = ?, "
                      "changed_at = ?, why = ? WHERE id = 1", (epoch + 1, acked, acked, _now_iso(), why))
            self._tx_note(self._TX_COUNTERS)
        return self.jrn_meta()

    def jrn_adopt(self, epoch: int, *, why: str, fork_i: int | None = None) -> dict | None:
        """Чужая эпоха больше моей (по `jstale`; из `st` её берёт jrn_pass, из события —
        jrn_adopt_epoch) — принять её без приращения: держатель — вторая сторона, здесь следование. Равная при держателе здесь — тоже (своя поднята по слову
        резерва, `jrn_raise`, а его гость держит тот же номер — два писателя под одним
        номером недопустимы). Меньше или уже следую — None."""
        cur_meta = self.jrn_meta()
        if int(epoch) < int(cur_meta["epoch"]) or (int(epoch) == int(cur_meta["epoch"]) and cur_meta["holder"] == "peer"):
            return None
        fork = self.jrn_last_i() if fork_i is None else int(fork_i)
        return self._jrn_meta_set(why, epoch=int(epoch), holder="peer", role="follower", fork_i=fork)

    def jrn_raise(self, epoch: int, *, why: str) -> dict | None:
        """Держатель: эпоха моей линии у резерва больше моей (база восстановлена из копии —
        jrn_meta в копию не идёт — или откатилась) — поднять свою до известной, оставаясь
        держателем. Свои неподтверждённые события — под новый номер: они мои, эпоха — метка
        периода писателя, а не их содержания. Не больше или не держатель — None."""
        cur_meta = self.jrn_meta()
        if cur_meta["role"] != "holder" or int(epoch) <= int(cur_meta["epoch"]):
            return None
        with self._full_sync() as c:
            c.execute("UPDATE jrn_events SET e = ? WHERE e = ? AND i > (SELECT acked FROM jrn_meta WHERE id = 1)",
                      (int(epoch), int(cur_meta["epoch"])))
            c.execute("UPDATE jrn_meta SET epoch = ?, changed_at = ?, why = ? WHERE id = 1",
                      (int(epoch), _now_iso(), why))
            self._tx_note(self._TX_COUNTERS)
        return self.jrn_meta()

    def jrn_rearm(self, *, why: str) -> dict:
        """Гость, уступивший эпоху, снова держатель по слову администратора резерва: эпоха + 1,
        точка — последнее применённое, и номера после неё — событиям новой эпохи (их основа
        применяет строго подряд с точки + 1). Отложенный хвост (`hold`: точки не было, правки
        в базе, чужого после него не применено) — обратно в jrn_events под новую эпоху теми же
        номерами; иначе счётчик номеров опускается до точки (откаченный хвост `wait` и новые
        решения — с точки + 1). Одной транзакцией под FULL. Сторож — в ней же: номера после
        точки не ровно события новой эпохи подряд — ValueError, ничего не меняется."""
        with self._full_sync() as c:
            c.execute("UPDATE jrn_meta SET why = why WHERE id = 1")      # замок писателя — до проверки
            row = c.execute("SELECT epoch, holder, applied, acked FROM jrn_meta WHERE id = 1").fetchone()
            if row is None or row[1] == "self":
                raise ValueError("держатель уже здесь")
            epoch, fork, acked = int(row[0]) + 1, int(row[2]), int(row[3])
            held = [int(r[0]) for r in c.execute("SELECT i FROM jrn_tail WHERE state = 'hold' ORDER BY i")]
            if held and (fork != acked or held != list(range(fork + 1, fork + 1 + len(held)))):
                raise ValueError(f"отложенный хвост {held[0]}…{held[-1]} не сразу после точки {fork}")
            if c.execute("SELECT 1 FROM jrn_events WHERE i > ? LIMIT 1", (fork,)).fetchone():
                raise ValueError(f"в журнале события после точки {fork}")
            c.execute("INSERT INTO jrn_events (i, e, t, op, k, c, o, at) SELECT i, ?, t, op, k, c, o, at FROM jrn_tail "
                      "WHERE state = 'hold'", (epoch,))
            c.execute("DELETE FROM jrn_tail WHERE state = 'hold'")
            c.execute("DELETE FROM sqlite_sequence WHERE name = 'jrn_events'")
            c.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('jrn_events', ?)", (fork + len(held),))
            c.execute("UPDATE jrn_meta SET epoch = ?, holder = 'self', role = 'holder', fork_i = ?, changed_at = ?, "
                      "why = ? WHERE id = 1", (epoch, fork, _now_iso(), why))
            top = c.execute("SELECT seq FROM sqlite_sequence WHERE name = 'jrn_events'").fetchone()[0]
            mine = [int(r[0]) for r in c.execute("SELECT i FROM jrn_events WHERE i > ? ORDER BY i", (fork,))]
            if int(top) != fork + len(held) or mine != held:
                raise ValueError(f"номера после точки {fork}: счётчик {top}, событий {len(mine)}")
            self._tx_note(self._TX_COUNTERS)
        return self.jrn_meta()

    def jrn_adopt_epoch(self, epoch: int) -> None:
        """В следовании: номер эпохи — держателя (он открылся сам после аварии, или моя
        выросла сменой роли без событий), роль та же. Под FULL — как остальные переходы эпохи."""
        with self._full_sync() as c:
            c.execute("UPDATE jrn_meta SET epoch = ? WHERE id = 1 AND role = 'follower' AND holder = 'peer'",
                      (int(epoch),))
            self._tx_note(self._TX_COUNTERS)

    def jrn_seen_reset(self, host: str) -> None:
        """Новый отъезд: счёт пачек клона начинается заново (новый гость)."""
        with self._tx() as c:
            c.execute("DELETE FROM jrn_seen WHERE host = ?", (str(host),))
            self._tx_note(self._TX_COUNTERS)

    def jrn_fence(self, *, why: str) -> dict | None:
        """Держатель без права писать (кворум 4.2.0: лишён большинства) — эпоха та же."""
        cur_meta = self.jrn_meta()
        if cur_meta["holder"] != "self" or cur_meta["role"] == "follower":
            return None
        return self._jrn_meta_set(why, role="follower")

    def jrn_unfence(self, *, why: str) -> dict | None:
        """Ограждение снято (кворум снова есть) — держатель снова пишет, эпоха та же."""
        cur_meta = self.jrn_meta()
        if cur_meta["holder"] != "self" or cur_meta["role"] == "holder":
            return None
        return self._jrn_meta_set(why, role="holder")

    @contextlib.contextmanager
    def jrn_aside(self):
        """Запись этого хоста о самой паре, пока решения пишет вторая сторона (удаление
        пары снимает роль администратора второго сервера — строки участника и роли, а
        они решения). Одной транзакцией под отметкой применения: запрет молчит и событием
        запись не уходит — пары больше нет, слать её некому. Отметку другие соединения
        не видят; отказ внутри откатывает и её."""
        with self._tx(immediate=True) as c:
            c.execute("UPDATE jrn_meta SET applying = 1 WHERE id = 1")
            try:
                yield
            finally:
                c.execute("UPDATE jrn_meta SET applying = 0 WHERE id = 1")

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
        import logging
        from awgbot.util.rsvjrn.apply import Event, undo
        fork = int(fork)
        log = logging.getLogger("awgbot.db")
        with self._tx() as c:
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
                    log.warning("журнал: событие хвоста %s (%s %s) не откатилось: %s", ev.i, ev.op, ev.t, why)
                c.execute("UPDATE jrn_tail SET state = 'wait' WHERE state = 'hold'")
            c.execute("UPDATE jrn_meta SET applied = ? WHERE id = 1 AND applied < ?", (fork, fork))
            self._tx_note(self._TX_COUNTERS)
        if rows:
            log.warning("журнал: хвост старой эпохи после %s — %d событий откачено, уйдут держателю", fork, len(rows))
        return len(rows)

    def _jrn_meta_set(self, why: str, *, keep_own: bool = False, **fields) -> dict:
        """Переход эпохи одной транзакцией с synchronous = FULL. Уход в следование от
        чужого держателя: свои события, которых резерв не подтвердил, — в хвост старой
        эпохи (jrn_tail): события держателя ложатся под теми же номерами и затёрли бы их;
        keep_own — оставить их в базе (возврат: основа их ждёт и применит, не хвост)."""
        to_follow = fields.get("holder") == "peer" and fields.get("role") == "follower" and not keep_own
        with self._full_sync() as c:
            c.execute("INSERT OR IGNORE INTO jrn_meta (id) VALUES (1)")
            if to_follow and "fork_i" in fields:
                # события держателя пойдут с fork_i + 1: применённое — по точку расхождения
                fields["applied"] = int(fields["fork_i"])
            if to_follow:
                # хвост — отложен (hold): откат и отправка — когда известна точка расхождения
                c.execute("INSERT OR REPLACE INTO jrn_tail (i, e, t, op, k, c, o, at, state) "
                          "SELECT i, e, t, op, k, c, o, at, 'hold' FROM jrn_events "
                          "WHERE i > (SELECT acked FROM jrn_meta WHERE id = 1) "
                          "AND e = (SELECT epoch FROM jrn_meta WHERE id = 1)")
                c.execute("DELETE FROM jrn_events WHERE i > (SELECT acked FROM jrn_meta WHERE id = 1) "
                          "AND e = (SELECT epoch FROM jrn_meta WHERE id = 1)")
            sets = ", ".join(f"{k} = ?" for k in fields)
            c.execute(f"UPDATE jrn_meta SET {sets}, changed_at = ?, why = ? WHERE id = 1",
                      (*fields.values(), _now_iso(), why))
            self._tx_note(self._TX_COUNTERS)          # переход эпохи — не данные пользователей: пакет не собирать
        return self.jrn_meta()

    # ── доставка: свои события и пачки ───────────────────────────────────────

    def jrn_last_i(self) -> int:
        """Последний номер события, когда-либо выданный этой базой (не переиспользуется; исключение —
        гость при возврате ему права записи, jrn_rearm: номера после точки — новой эпохе)."""
        row = self._connection().execute("SELECT seq FROM sqlite_sequence WHERE name = 'jrn_events'").fetchone()
        return int(row[0]) if row and row[0] is not None else 0

    def jrn_bump(self, upto: int) -> None:
        """Номера событий дальше upto (у резерва есть номера, которых в этой базе уже нет:
        пропало питание или база восстановлена) — следующее событие получит upto + 1."""
        with self._tx() as c:
            if c.execute("SELECT 1 FROM sqlite_sequence WHERE name = 'jrn_events'").fetchone():
                c.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'jrn_events' AND seq < ?",
                          (int(upto), int(upto)))
            else:
                c.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('jrn_events', ?)", (int(upto),))
            self._tx_note(self._TX_COUNTERS)

    def jrn_capture_set(self, on: bool) -> bool:
        """Захват событий включить/выключить; была ли смена."""
        if bool(self.jrn_meta()["capture"]) == bool(on):
            return False
        with self._tx() as c:
            c.execute("UPDATE jrn_meta SET capture = ? WHERE id = 1", (1 if on else 0,))
            if not on:                                    # прежний путь: накопленное не понадобится
                moments.clear(c.connection)
                c.execute("DELETE FROM jrn_events")
                c.execute("DELETE FROM jrn_counts")
            self._tx_note(self._TX_COUNTERS)
        return True

    def jrn_events_after(self, after: int, limit: int = 256, epoch: int | None = None) -> list:
        """События с номером больше after (только эпохи epoch, если задана) — по порядку."""
        from awgbot.util.rsvjrn.apply import Event
        sql, args = "SELECT i, e, t, op, k, c, o, at FROM jrn_events WHERE i > ?", [int(after)]
        if epoch is not None:
            sql, args = sql + " AND e = ?", args + [int(epoch)]
        rows = self._connection().execute(sql + " ORDER BY i LIMIT ?", args + [int(limit)]).fetchall()
        return [Event.from_row(tuple(r)) for r in rows]

    def jrn_first_i(self) -> int:
        row = self._connection().execute("SELECT MIN(i) FROM jrn_events").fetchone()
        return int(row[0]) if row and row[0] is not None else 0

    def jrn_acked_set(self, i: int, *, drop: bool = True) -> None:
        """Резерв подтвердил свои события по i: отметка; подтверждённые — прочь, их моменты
        решений — в jrn_moments (правило «позднее главнее» при переносе хвоста)."""
        with self._tx() as c:
            c.execute("UPDATE jrn_meta SET acked = ? WHERE id = 1 AND acked < ?", (int(i), int(i)))
            if drop:
                moments.keep(c.connection, int(i))
                c.execute("DELETE FROM jrn_events WHERE i <= ?", (int(i),))
            self._tx_note(self._TX_COUNTERS)

    # Пачки счётчиков этого хоста: одна неподтверждённая (cnt_bn > cnt_ack) повторяется той же —
    # те же строки (cnt_s0, cnt_s1]; новая — только после подтверждения. Состояние — в jrn_meta
    # с synchronous = FULL: потеряй его пропажа питания, повтор вышел бы другой пачкой под тем же
    # номером, и получатель счёл бы её повтором.

    def _cnt_meta(self) -> tuple[int, int, int, int]:
        row = self._connection().execute("SELECT cnt_bn, cnt_ack, cnt_s0, cnt_s1 FROM jrn_meta WHERE id = 1").fetchone()
        return tuple(int(x or 0) for x in row) if row else (0, 0, 0, 0)

    def _cnt_set(self, **fields) -> None:
        with self._full_sync() as c:
            sets = ", ".join(f"{k} = ?" for k in fields)
            c.execute(f"UPDATE jrn_meta SET {sets} WHERE id = 1", tuple(fields.values()))
            self._tx_note(self._TX_COUNTERS)

    def jrn_counts_out(self, host: str):
        """Пачка к отправке: неподтверждённая — она же; иначе новая из строк после
        последней; нечего — None."""
        from awgbot.util.rsvjrn import counts
        bn, ack, s0, s1 = self._cnt_meta()
        conn = self._connection()
        if bn > ack:
            b = counts.fold(conn, host, s0, s1, bn=bn)
            if b is not None:
                return b
            self._cnt_set(cnt_ack=bn)                         # строк пачки нет (сняты снимком) — подтверждена
        b = counts.fold(conn, host, s1, bn=bn + 1)
        if b is None:
            return None
        self._cnt_set(cnt_bn=b.bn, cnt_s0=b.s0, cnt_s1=b.s1)
        return b

    def jrn_counts_acked(self, bn: int) -> bool:
        """Получатель подтвердил пачку bn: её строки — прочь. Номер не той пачки — нет."""
        from awgbot.util.rsvjrn import counts
        cbn, ack, _s0, s1 = self._cnt_meta()
        if int(bn) != cbn or cbn <= ack:
            return False
        with self._tx() as c:
            counts.drop_sent(c.connection, s1)
            self._tx_note(self._TX_COUNTERS)
        self._cnt_set(cnt_ack=cbn)
        return True

    def jrn_counts_cover(self, cs: int, cb: int) -> None:
        """Снимок принят: строки по cs в нём учтены, пачки по cb — тоже."""
        from awgbot.util.rsvjrn import counts
        cbn, ack, s0, s1 = self._cnt_meta()
        with self._tx() as c:
            counts.drop_sent(c.connection, int(cs))
            self._tx_note(self._TX_COUNTERS)
        fields = {"cnt_s1": max(s1, int(cs))}
        if cbn <= int(cb):
            fields["cnt_ack"] = cbn
        self._cnt_set(**fields)

    def jrn_counts_raise(self, bn: int) -> None:
        """У получателя номер пачек больше моего (моё состояние потеряно: восстановление):
        счёт — от его номера, строки неподтверждённой пачки уйдут следующей."""
        cbn, ack, s0, s1 = self._cnt_meta()
        if int(bn) <= cbn:
            return
        self._cnt_set(cnt_bn=int(bn), cnt_ack=int(bn), cnt_s1=s0 if cbn > ack else s1)

    def jrn_counts_bn(self) -> int:
        return self._cnt_meta()[0]

    # ── применение чужого (следование, гость) ────────────────────────────────

    def jrn_apply(self, events: list, *, sender=None):
        """События держателя — одной транзакцией применителя (util/rsvjrn/apply).
        `sender` — отправитель событий гость (да/нет): события второй стороны
        проходят приём (util/rsvjrn/admit)."""
        from awgbot.util.rsvjrn import apply as _apply
        from awgbot.agent import access_cache
        conn = self._connection()
        if conn.in_transaction:
            conn.commit()
        res = _apply.apply(conn, events, sender=sender)
        self._hot_state_drop()                          # коммит мимо _tx: события пишут и состояние переезда
        access_cache.invalidate_all()
        return res

    def jrn_counts_apply(self, batch) -> bool | None:
        from awgbot.util.rsvjrn import counts
        conn = self._connection()
        if conn.in_transaction:
            conn.commit()
        return counts.apply(conn, batch)

    # ── журнал: операции держателя над счётчиками и дельты ──────────────────
    # Запись счётчиков опросом триггер не отличит от сброса или сложения пары —
    # эти три метода пишут событие сами, в своей транзакции (cur — её курсор).

    def _jrn_op(self, cur, op: str, args: dict) -> None:
        """Сброс месяца, сброс периода, сложение пары переезда — решения держателя:
        у следующего — отказ, у держателя при журнале — событие той же транзакцией."""
        import json
        import sqlite3
        from awgbot.util.rsvjrn import triggers
        row = cur.execute("SELECT role, applying FROM jrn_meta WHERE id = 1").fetchone()
        if row is not None and row[0] != "holder" and not row[1]:
            raise sqlite3.IntegrityError(triggers.REFUSAL_MSG)
        cur.execute(f"INSERT INTO jrn_events (e, t, op, k, at) SELECT m.epoch, 'device_traffic', ?, ?, {triggers.AT_NOW} "
                    f"{triggers.CAPTURE_FROM}", (op, json.dumps(args, sort_keys=True)))

    def _jrn_counts(self, cur, rows: list[tuple]) -> None:
        """Дельты счётчиков этого хоста — в jrn_counts той же транзакцией (при журнале,
        не при применении чужих): [(device_id, rx, tx, rf_rx, rf_tx, hs)]. Метка
        месяца — месяц последнего сброса (`last_monthly_reset`), а не календарь:
        дельта, снятая до сброса, у получателя уйдёт в архив того месяца, а не в
        счётчики после сброса (сброс бывает и не 1-го числа)."""
        if not rows:
            return
        from awgbot.util import timeutil
        from awgbot.util.rsvjrn import triggers
        month = timeutil.now().strftime("%Y-%m")
        cur.executemany("INSERT INTO jrn_counts (month, device_id, rx, tx, rf_rx, rf_tx, hs) "
                        f"SELECT COALESCE({_state.value_sql('last_monthly_reset')}, ?), "
                        f"?, ?, ?, ?, ?, ? {triggers.CAPTURE_FROM}", [(month, *r) for r in rows])

    # ── хвост старой эпохи ────────────────────────────────────────────────────

    def jrn_tail_rows(self, states: tuple[str, ...] = ("wait",)) -> list:
        """События хвоста (свои, после точки расхождения) — по порядку: `wait` — откачены,
        к отправке; `hold` — отложены до точки расхождения."""
        from awgbot.util.rsvjrn.apply import Event
        marks = ", ".join("?" for _ in states)
        rows = self._connection().execute(f"SELECT i, e, t, op, k, c, o, at FROM jrn_tail WHERE state IN ({marks}) "
                                          "ORDER BY i", tuple(states)).fetchall()
        return [Event.from_row(tuple(r)) for r in rows]

    def jrn_tail_drop_held(self) -> None:
        """Отложенный хвост (точки не было) — прочь: правки так и остались в базе."""
        with self._tx() as c:
            c.execute("DELETE FROM jrn_tail WHERE state = 'hold'")
            self._tx_note(self._TX_COUNTERS)

    def jrn_tail_drop(self) -> None:
        with self._tx() as c:
            c.execute("DELETE FROM jrn_tail")
            self._tx_note(self._TX_COUNTERS)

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
