"""store.py — хранилище модуля traffic: счётчики и пределы устройств, квота
профиля, базы дельт опроса, архивы, состояние учёта.

Чужих таблиц хранилище не читает: чьё устройство и стоит ли оно в слоте шлюза,
модулю говорит модуль устройств — сюда приходят номера.

Журнал пары. Решения (предел, квота, отметки уведомлений) журнал берёт сам —
триггерами соединения. Запись счётчиков опросом триггер не отличит от
обнуления месяца или периода и от сложения пары переезда — событие о дельтах и
об этих трёх операциях пишет `Journal` той же транзакцией, что и запись.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import ContextManager, Final, Iterable, Mapping, Protocol, Sequence

from awgbot.agent.kernel import state, storebase
from awgbot.agent.kernel.db import COUNTERS, Kernel

Row = sqlite3.Row
# дельта журналу: (устройство, rx, tx, rf_rx, rf_tx, рукопожатие)
CountRow = tuple[int, int, int, int, int, int | None]

_COUNTERS: Final = ("traffic_limit, traffic_rx_month, traffic_tx_month, traffic_rx_period, traffic_tx_period, "
                    "rf_rx_month, rf_tx_month")
# таблицы модуля, чьи колонки прежний слой базы правит точечно, → колонка ключа строки
_ROW_KEYS: Final = {"client_quota": "client_id", "device_traffic": "device_id"}
# истории модуля, которые чистит срок хранения
_HISTORIES: Final = frozenset({"client_quota_histories", "device_quota_histories", "traffic_monthly",
                               "server_traffic_monthly"})


class Journal(Protocol):
    """События журнала пары, которых триггер не видит, — порт от сборки (журнал
    пары — у прежнего слоя). Следующему — отказ записи, как у триггеров."""

    def op(self, name: str, args: Mapping[str, int | str]) -> None:
        """Операция держателя над счётчиками: `month`, `period`, `tmerge`."""

    def counts(self, rows: Sequence[CountRow]) -> None:
        """Дельты счётчиков этого хоста."""


@dataclass(frozen=True)
class Counters:
    """Строка счётчиков устройства."""
    limit: int
    rx_month: int
    tx_month: int
    rx_period: int
    tx_period: int
    rf_rx: int
    rf_tx: int

    @property
    def used(self) -> int:
        """Расход месяца против предела — в обе стороны."""
        return self.rx_month + self.tx_month


@dataclass(frozen=True)
class Quota:
    limit: int
    bonus: int
    granted: bool
    marks: frozenset[str]                               # отметки уведомлений месяца: 'cli80', 'dev_over:7' …


def _marks(csv: object) -> frozenset[str]:
    return frozenset(x for x in str(csv or "").split(",") if x.strip())


def _counters(r: Row) -> Counters:
    return Counters(limit=int(r["traffic_limit"]), rx_month=int(r["traffic_rx_month"]),
                    tx_month=int(r["traffic_tx_month"]), rx_period=int(r["traffic_rx_period"]),
                    tx_period=int(r["traffic_tx_period"]), rf_rx=int(r["rf_rx_month"]), rf_tx=int(r["rf_tx_month"]))


def _slots(ids: Sequence[int]) -> str:
    return ", ".join("?" for _ in ids)


class Store:
    def __init__(self, kernel: Kernel, journal: Journal) -> None:
        self._db: Final = storebase.Store(kernel)
        self._kernel: Final = kernel
        self._journal: Final = journal

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        return self._kernel.snapshot()

    def _q(self, sql: str, args: Sequence[object] = ()) -> sqlite3.Cursor:
        return self._db.conn().execute(sql, tuple(args))

    def _counted(self) -> None:
        """Писатели счётчиков отмечают это ПОСЛЕ записи: опрос — не повод для
        пакета переезда (вид транзакции — у ядра)."""
        self._kernel.note(COUNTERS)

    # ── состояние учёта ──────────────────────────────────────────────────────

    def state_get(self, key: str) -> str | None:
        return state.get(self._db.conn(), key)

    def state_put(self, key: str, value: str) -> bool:
        """То же значение не пишется и не коммитится: отметки опроса идут каждый такт."""
        with self.tx():
            if state.get(self._db.conn(), key) == value:
                return False
            state.put(self._db.conn(), key, value)
            self._counted()
            return True

    # ── счётчики устройств ───────────────────────────────────────────────────

    def counters(self, ids: Iterable[int]) -> dict[int, Counters]:
        """Строки счётчиков названных устройств; устройства без строки в ответе нет."""
        want = sorted({int(i) for i in ids})
        if not want:
            return {}
        return {int(r["device_id"]): _counters(r) for r in self._q(
            f"SELECT device_id, {_COUNTERS} FROM device_traffic WHERE device_id IN ({_slots(want)})", want)}

    def counters_all(self) -> dict[int, Counters]:
        return {int(r["device_id"]): _counters(r) for r in self._q(f"SELECT device_id, {_COUNTERS} FROM device_traffic")}

    def month_sums(self) -> tuple[int, int]:
        r = self._q("SELECT COALESCE(SUM(traffic_rx_month), 0) AS rx, COALESCE(SUM(traffic_tx_month), 0) AS tx "
                    "FROM device_traffic").fetchone()
        return int(r["rx"]), int(r["tx"])

    def rf_sums(self) -> tuple[int, int]:
        r = self._q("SELECT COALESCE(SUM(rf_rx_month), 0) AS rx, COALESCE(SUM(rf_tx_month), 0) AS tx "
                    "FROM device_traffic").fetchone()
        return int(r["rx"]), int(r["tx"])

    def add(self, rows: Sequence[tuple[int, int, int]]) -> None:
        """Дельты опроса [(устройство, rx, tx)] — в месяц и в период."""
        if not rows:
            return
        with self.tx():
            self._db.conn().executemany(
                """UPDATE device_traffic
                   SET traffic_rx_month = traffic_rx_month + ?, traffic_tx_month = traffic_tx_month + ?,
                       traffic_rx_period = traffic_rx_period + ?, traffic_tx_period = traffic_tx_period + ?
                   WHERE device_id = ?""",
                [(rx, tx, rx, tx, d) for d, rx, tx in rows])
            self._journal.counts([(d, rx, tx, 0, 0, None) for d, rx, tx in rows])
            self._counted()

    def rf_add(self, rows: Sequence[tuple[int, int, int]]) -> None:
        """Дельты трафика через шлюзы [(устройство, ↑, ↓)]: ↑ устройства — rf_rx, ↓ — rf_tx."""
        if not rows:
            return
        with self.tx():
            self._db.conn().executemany(
                "UPDATE device_traffic SET rf_rx_month = rf_rx_month + ?, rf_tx_month = rf_tx_month + ? "
                "WHERE device_id = ?", [(up, dn, d) for d, up, dn in rows])
            self._journal.counts([(d, 0, 0, up, dn, None) for d, up, dn in rows])
            self._counted()

    def limit_put(self, device: int, limit: int) -> None:
        with self.tx():
            self._q("UPDATE device_traffic SET traffic_limit = ? WHERE device_id = ?", (int(limit), int(device)))

    def month_zero(self, month: str) -> None:
        """Обнулить месячные счётчики всех устройств; отметка месяца сброса — той
        же транзакцией: по ней журнал метит дельты (до сброса — прошлый месяц)."""
        with self.tx():
            self._journal.op("month", {"month": month})
            state.put(self._db.conn(), "last_monthly_reset", month)
            self._q("UPDATE device_traffic SET traffic_rx_month = 0, traffic_tx_month = 0, "
                    "rf_rx_month = 0, rf_tx_month = 0")

    def period_zero(self, profile: int, ids: Sequence[int]) -> None:
        """Обнулить счётчики периода устройств профиля `ids`; месячные не трогаются."""
        with self.tx():
            self._journal.op("period", {"client_id": int(profile)})
            want = [int(i) for i in ids]
            if want:
                self._q("UPDATE device_traffic SET traffic_rx_period = 0, traffic_tx_period = 0 "
                        f"WHERE device_id IN ({_slots(want)})", want)

    def merge(self, src: int, dst: int) -> None:
        """Сложить счётчики `src` в `dst`: потребление окна переезда размазано по
        паре, и удаление старой записи без сложения унесло бы половину месяца."""
        with self.tx():
            self._journal.op("tmerge", {"src": int(src), "dst": int(dst)})
            self._q(
                """UPDATE device_traffic SET
                     traffic_rx_month  = traffic_rx_month  + COALESCE((SELECT traffic_rx_month  FROM device_traffic WHERE device_id = ?), 0),
                     traffic_tx_month  = traffic_tx_month  + COALESCE((SELECT traffic_tx_month  FROM device_traffic WHERE device_id = ?), 0),
                     traffic_rx_period = traffic_rx_period + COALESCE((SELECT traffic_rx_period FROM device_traffic WHERE device_id = ?), 0),
                     traffic_tx_period = traffic_tx_period + COALESCE((SELECT traffic_tx_period FROM device_traffic WHERE device_id = ?), 0),
                     rf_rx_month       = rf_rx_month       + COALESCE((SELECT rf_rx_month       FROM device_traffic WHERE device_id = ?), 0),
                     rf_tx_month       = rf_tx_month       + COALESCE((SELECT rf_tx_month       FROM device_traffic WHERE device_id = ?), 0)
                   WHERE device_id = ?""", (src, src, src, src, src, src, dst))

    # ── базы дельт ───────────────────────────────────────────────────────────

    def samples(self) -> dict[int, tuple[int, int]]:
        return {int(r["device_id"]): (int(r["last_rx"]), int(r["last_tx"])) for r in
                self._q("SELECT device_id, last_rx, last_tx FROM traffic_samples")}

    def samples_put(self, rows: Sequence[tuple[int, int, int]], at: str) -> None:
        if not rows:
            return
        with self.tx():
            self._db.conn().executemany(
                """INSERT INTO traffic_samples (device_id, last_rx, last_tx, last_update) VALUES (?, ?, ?, ?)
                   ON CONFLICT(device_id) DO UPDATE SET
                     last_rx = excluded.last_rx, last_tx = excluded.last_tx, last_update = excluded.last_update""",
                [(d, rx, tx, at) for d, rx, tx in rows])
            self._counted()

    def rf_samples(self) -> dict[int, tuple[int, int]]:
        return {int(r["device_id"]): (int(r["last_up"]), int(r["last_dn"])) for r in
                self._q("SELECT device_id, last_up, last_dn FROM rf_samples")}

    def rf_samples_put(self, rows: Sequence[tuple[int, int, int]], at: str) -> None:
        if not rows:
            return
        with self.tx():
            self._db.conn().executemany(
                """INSERT INTO rf_samples (device_id, last_up, last_dn, last_update) VALUES (?, ?, ?, ?)
                   ON CONFLICT(device_id) DO UPDATE SET
                     last_up = excluded.last_up, last_dn = excluded.last_dn, last_update = excluded.last_update""",
                [(d, up, dn, at) for d, up, dn in rows])
            self._counted()

    # ── квота профиля ────────────────────────────────────────────────────────

    def quota(self, profile: int) -> Quota | None:
        r = self._q("SELECT traffic_limit, bonus_bytes, bonus_granted_month, traffic_notified FROM client_quota "
                    "WHERE client_id = ?", (int(profile),)).fetchone()
        if r is None:
            return None
        return Quota(limit=int(r["traffic_limit"]), bonus=int(r["bonus_bytes"]),
                     granted=bool(r["bonus_granted_month"]), marks=_marks(r["traffic_notified"]))

    def quota_limit_put(self, profile: int, limit: int) -> None:
        with self.tx():
            self._q("UPDATE client_quota SET traffic_limit = ? WHERE client_id = ?", (int(limit), int(profile)))

    def bonus_put(self, profile: int, bonus: int, granted: bool) -> None:
        with self.tx():
            self._q("UPDATE client_quota SET bonus_bytes = ?, bonus_granted_month = ? WHERE client_id = ?",
                    (int(bonus), int(granted), int(profile)))

    def marks_add(self, profile: int, mark: str) -> None:
        """Отметить уведомление месяца (то же второй раз — ничего)."""
        with self.tx(immediate=True):                   # чтение и запись перечня — под одним замком
            got = self.quota(profile)
            if got is None or mark in got.marks:
                return
            self._marks_put(profile, got.marks | {mark})

    def marks_drop(self, profile: int, mark: str) -> None:
        """Снять одну отметку: уведомление сможет прийти снова."""
        with self.tx(immediate=True):
            got = self.quota(profile)
            if got is None or mark not in got.marks:
                return
            self._marks_put(profile, got.marks - {mark})

    def marks_clear(self, profile: int) -> None:
        with self.tx():
            self._q("UPDATE client_quota SET traffic_notified = '' WHERE client_id = ?", (int(profile),))

    def _marks_put(self, profile: int, marks: Iterable[str]) -> None:
        self._q("UPDATE client_quota SET traffic_notified = ? WHERE client_id = ?",
                (",".join(sorted(marks)), int(profile)))

    # ── архивы ───────────────────────────────────────────────────────────────

    def quota_archive(self, profile: int, reason: str, at: str) -> None:
        """Снимок квоты в историю; строка квоты остаётся."""
        with self.tx():
            r = self._q("SELECT traffic_limit, bonus_bytes, bonus_granted_month FROM client_quota WHERE client_id = ?",
                        (int(profile),)).fetchone()
            if r is None:
                return
            self._q("""INSERT INTO client_quota_histories
                       (client_id, traffic_limit, bonus_bytes, bonus_granted_month, archived_at, close_reason)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (int(profile), r["traffic_limit"], r["bonus_bytes"], r["bonus_granted_month"], at, reason))

    def device_quota_archive(self, device: int, profile: int, reason: str, at: str) -> None:
        """Снимок предела устройства в историю перед изменением."""
        with self.tx():
            r = self._q("SELECT traffic_limit FROM device_traffic WHERE device_id = ?", (int(device),)).fetchone()
            if r is None:
                return
            self._q("""INSERT INTO device_quota_histories (device_id, client_id, traffic_limit, archived_at, close_reason)
                       VALUES (?, ?, ?, ?, ?)""", (int(device), int(profile), r["traffic_limit"], at, reason))

    def month_archive(self, month: str, owners: Mapping[int, int], at: str) -> None:
        """Снимок месяца `month` по каждому устройству перед обнулением; `owners` —
        чьё устройство. Нулевые месяцы не пишутся, устройства без владельца — тоже."""
        with self.tx():
            rows = self._q("SELECT device_id, traffic_rx_month, traffic_tx_month, rf_rx_month, rf_tx_month "
                           "FROM device_traffic").fetchall()
            for r in rows:
                dev = int(r["device_id"])
                if dev not in owners or not (r["traffic_rx_month"] or r["traffic_tx_month"]
                                             or r["rf_rx_month"] or r["rf_tx_month"]):
                    continue
                self._q("""INSERT INTO traffic_monthly (device_id, client_id, month, rx, tx, rf_rx, rf_tx, archived_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (dev, owners[dev], month, r["traffic_rx_month"], r["traffic_tx_month"],
                         r["rf_rx_month"], r["rf_tx_month"], at))

    def history_purge(self, table: str, cutoff_iso: str, batch_size: int) -> int:
        """Пачка записей истории старше `cutoff_iso` — прочь; ответ — сколько снято."""
        if table not in _HISTORIES:
            raise ValueError(f"история {table!r} — не этого модуля")
        return int(self._q(f"DELETE FROM {table} WHERE rowid IN ("
                           f"  SELECT rowid FROM {table} WHERE archived_at < ? LIMIT ?)",
                           (cutoff_iso, batch_size)).rowcount)

    # ── прежний слой базы ────────────────────────────────────────────────────
    # Записи ниже зовутся в транзакции вызывающего (слой базы её открыл): своей у них нет,
    # отметку вида транзакции ставит он.

    def quota_new(self, profile: int, limit: int) -> None:
        """Строка квоты нового профиля."""
        self._q("INSERT INTO client_quota (client_id, traffic_limit) VALUES (?, ?)", (profile, limit))

    def quota_empty(self, profile: int) -> None:
        """Строка квоты гостевого и служебного профиля — умолчания схемы."""
        self._q("INSERT INTO client_quota (client_id) VALUES (?)", (profile,))

    def marks_row(self, profile: int) -> Row | None:
        """Строка с отметками уведомлений месяца (как лежит в базе)."""
        row: Row | None = self._q("SELECT traffic_notified FROM client_quota WHERE client_id = ?",
                                  (profile,)).fetchone()
        return row

    def counters_new(self, device: int, limit: int) -> None:
        """Строка счётчиков нового устройства."""
        self._q("INSERT INTO device_traffic (device_id, traffic_limit) VALUES (?, ?)", (device, limit))

    def columns_put(self, table: str, key: int, cols: Mapping[str, object]) -> None:
        """Точечная правка колонок строки квоты профиля или счётчиков устройства."""
        column = _ROW_KEYS.get(table)
        if column is None:
            raise ValueError(f"таблица {table!r} — не этого модуля")
        assignments = ", ".join(f"{c} = ?" for c in cols)
        values = list(cols.values()) + [key]
        self._db.conn().execute(f"UPDATE {table} SET {assignments} WHERE {column} = ?", values)

    def first_handshake(self, device: int, value: str) -> bool:
        """Записать первое рукопожатие устройства; True — только тому, кто записал
        (условие — в самом UPDATE)."""
        cur = self._q(
            "UPDATE device_traffic SET last_handshake = ? WHERE device_id = ? "
            "AND (last_handshake IS NULL OR last_handshake = '')",
            (value, device))
        return bool(cur.rowcount == 1)

    def missing_counts(self) -> dict[int, int]:
        return {int(r["device_id"]): int(r["missing_count"]) for r in self._q(
            "SELECT device_id, missing_count FROM device_traffic")}

    def server_rf_archive(self, month: str, rx: int, tx: int, at: str) -> None:
        """Итог трафика сервера через шлюзы за месяц; нулевой месяц не пишется."""
        if not rx and not tx:
            return
        with self.tx():
            self._q("INSERT INTO server_traffic_monthly (month, rf_rx, rf_tx, archived_at) VALUES (?, ?, ?, ?)",
                    (month, int(rx), int(tx), at))
