"""store — хранилище модуля traffic: счётчики и пределы устройств, квота профиля, базы дельт опроса,
истории, ключи учёта `st_traffic`.

Чужих таблиц хранилище не читает: чьё устройство и стоит ли оно в слоте шлюза, модулю говорит модуль
устройств — сюда приходят номера. Строки счётчиков и квоты ленивые: запись заводит строку, если её нет;
чтение строки, которой нет, — нули и предела нет. Записи, которые пишет опрос (счётчики, базы, отметки
связи и ключи учёта), отмечает счётчиками вызывающий — после своей последней записи.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import ContextManager, Final, Iterable, Mapping, Sequence

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import COUNTERS, Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import owners

OWNER: Final = "agent.traffic"
MODULE: Final = "traffic"

_COLS: Final = ("traffic_limit, traffic_rx_month, traffic_tx_month, traffic_rx_period, traffic_tx_period, "
                "rf_rx_month, rf_tx_month, last_handshake")


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


@dataclass(frozen=True)
class Counters:
    """Строка счётчиков устройства; `handshake` — последнее рукопожатие (unix), `None` — не было."""
    limit: int = 0
    rx_month: int = 0
    tx_month: int = 0
    rx_period: int = 0
    tx_period: int = 0
    rf_rx: int = 0
    rf_tx: int = 0
    handshake: int | None = None

    @property
    def used(self) -> int:
        """Расход месяца против предела — в обе стороны."""
        return self.rx_month + self.tx_month


NONE: Final = Counters()


@dataclass(frozen=True)
class Quota:
    limit: int = 0
    bonus: int = 0
    granted: bool = False
    marks: frozenset[str] = frozenset()                  # отметки сказанного за месяц: 'cli80', 'dev_over:7' …


NO_QUOTA: Final = Quota()


@dataclass(frozen=True)
class Sample:
    """База дельты опроса: показания и ключ пира, с которого она снята (пусто — не известен)."""
    rx: int
    tx: int
    public_key: str


def _counters(r: sqlite3.Row) -> Counters:
    hs = r["last_handshake"]
    return Counters(limit=int(r["traffic_limit"]), rx_month=int(r["traffic_rx_month"]),
                    tx_month=int(r["traffic_tx_month"]), rx_period=int(r["traffic_rx_period"]),
                    tx_period=int(r["traffic_tx_period"]), rf_rx=int(r["rf_rx_month"]), rf_tx=int(r["rf_tx_month"]),
                    handshake=int(hs) if hs else None)


def _marks(csv: object) -> frozenset[str]:
    return frozenset(x for x in str(csv or "").split(",") if x.strip())


def _slots(ids: Sequence[int]) -> str:
    return ", ".join("?" for _ in ids)


_ROW: Final = "INSERT OR IGNORE INTO device_traffic (device_id) VALUES (?)"
_QUOTA_ROW: Final = "INSERT OR IGNORE INTO client_quota (client_id) VALUES (?)"


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._db: Final = storebase.Store(kernel, module=MODULE)
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        return self._kernel.snapshot()

    def counted(self) -> None:
        """Запись транзакции до этого места — счётчики: не повод для пакета переезда."""
        self._kernel.note(COUNTERS)

    def _q(self, sql: str, args: Sequence[object] = ()) -> sqlite3.Cursor:
        return self._db.conn().execute(sql, tuple(args))

    def _many(self, sql: str, rows: Iterable[Sequence[object]]) -> None:
        self._db.conn().executemany(sql, [tuple(r) for r in rows])

    # ── ключи учёта ──────────────────────────────────────────────────────────

    def state(self, key: str) -> str | None:
        return self._state.get(key)

    def state_put(self, key: str, value: str) -> bool:
        """То же значение не пишется: отметки опроса идут каждый такт."""
        return self._state.put(key, value, skip_same=True)

    # ── счётчики устройств ───────────────────────────────────────────────────

    def counters(self, ids: Iterable[int]) -> dict[int, Counters]:
        """Строки счётчиков названных устройств; строки нет — в ответе нет (нули — у читателя)."""
        want = sorted({int(i) for i in ids})
        if not want:
            return {}
        return {int(r["device_id"]): _counters(r) for r in self._q(
            f"SELECT device_id, {_COLS} FROM device_traffic WHERE device_id IN ({_slots(want)})", want)}

    def sums(self) -> tuple[int, int, int, int]:
        """(месяц ↓ от устройств, месяц ↑ к устройствам, через шлюзы от, через шлюзы к) по всем строкам."""
        r = self._q("SELECT COALESCE(SUM(traffic_rx_month), 0), COALESCE(SUM(traffic_tx_month), 0), "
                    "COALESCE(SUM(rf_rx_month), 0), COALESCE(SUM(rf_tx_month), 0) FROM device_traffic").fetchone()
        return int(r[0]), int(r[1]), int(r[2]), int(r[3])

    def add(self, rows: Sequence[tuple[int, int, int]]) -> None:
        """Дельты опроса [(устройство, rx, tx)] — в месяц и в период."""
        if not rows:
            return
        with self.tx():
            self._many(_ROW, [(d,) for d, _rx, _tx in rows])
            self._many("UPDATE device_traffic SET traffic_rx_month = traffic_rx_month + ?, "
                       "traffic_tx_month = traffic_tx_month + ?, traffic_rx_period = traffic_rx_period + ?, "
                       "traffic_tx_period = traffic_tx_period + ? WHERE device_id = ?",
                       [(rx, tx, rx, tx, d) for d, rx, tx in rows])

    def rf_add(self, rows: Sequence[tuple[int, int, int]]) -> None:
        """Дельты трафика через шлюзы [(устройство, ↑ устройства, ↓ устройства)] → `rf_rx`, `rf_tx`."""
        if not rows:
            return
        with self.tx():
            self._many(_ROW, [(d,) for d, _up, _dn in rows])
            self._many("UPDATE device_traffic SET rf_rx_month = rf_rx_month + ?, rf_tx_month = rf_tx_month + ? "
                       "WHERE device_id = ?", [(up, dn, d) for d, up, dn in rows])

    def handshakes_put(self, rows: Sequence[tuple[int, int]]) -> None:
        """Отметки связи [(устройство, unix)]."""
        if not rows:
            return
        with self.tx():
            self._many(_ROW, [(d,) for d, _at in rows])
            self._many("UPDATE device_traffic SET last_handshake = ? WHERE device_id = ?",
                       [(at, d) for d, at in rows])

    def period_add(self, rows: Sequence[tuple[int, int, int]]) -> None:
        """Дельты прошлого месяца [(устройство, rx, tx)] — только в период: месячные счётчики уже сброшены."""
        if not rows:
            return
        with self.tx():
            self._many(_ROW, [(d,) for d, _rx, _tx in rows])
            self._many("UPDATE device_traffic SET traffic_rx_period = traffic_rx_period + ?, "
                       "traffic_tx_period = traffic_tx_period + ? WHERE device_id = ?",
                       [(rx, tx, d) for d, rx, tx in rows])

    def handshakes_raise(self, rows: Sequence[tuple[int, int]]) -> None:
        """Отметки связи [(устройство, unix)] — только позже записанной: пачка журнала пары, доехавшая
        повтором позже, отметку не откатывает."""
        if not rows:
            return
        with self.tx():
            self._many(_ROW, [(d,) for d, _at in rows])
            self._many("UPDATE device_traffic SET last_handshake = ? WHERE device_id = ? AND (last_handshake IS NULL "
                       "OR last_handshake = '' OR CAST(last_handshake AS INTEGER) < ?)",
                       [(at, d, at) for d, at in rows])

    def limit_put(self, device: int, limit: int) -> None:
        with self.tx():
            self._q(_ROW, (int(device),))
            self._q("UPDATE device_traffic SET traffic_limit = ? WHERE device_id = ?", (int(limit), int(device)))

    def month_zero(self) -> None:
        """Обнулить месячные счётчики всех устройств."""
        with self.tx():
            if self._q("SELECT 1 FROM device_traffic WHERE traffic_rx_month != 0 OR traffic_tx_month != 0 "
                       "OR rf_rx_month != 0 OR rf_tx_month != 0 LIMIT 1").fetchone():
                self._q("UPDATE device_traffic SET traffic_rx_month = 0, traffic_tx_month = 0, "
                        "rf_rx_month = 0, rf_tx_month = 0")

    def period_zero(self, ids: Sequence[int]) -> None:
        """Обнулить счётчики периода устройств `ids`; месячные не трогаются."""
        want = sorted({int(i) for i in ids})
        if not want:
            return
        with self.tx():
            self._q("UPDATE device_traffic SET traffic_rx_period = 0, traffic_tx_period = 0 "
                    f"WHERE device_id IN ({_slots(want)}) AND (traffic_rx_period != 0 OR traffic_tx_period != 0)",
                    want)

    def merge(self, src: int, dst: int) -> None:
        """Перенести счётчики `src` в `dst` (сложением — у `dst` свой накопленный расход): потребление
        окна переезда размазано по паре, и снятие записи без сложения унесло бы его часть. У `src` после
        переноса — нули: второй перенос той же пары (явный вызов и снятие записи пары) не сложит дважды."""
        got = self.counters([src]).get(int(src))
        if got is None or src == dst:
            return
        with self.tx():
            self._q(_ROW, (int(dst),))
            self._q("UPDATE device_traffic SET traffic_rx_month = traffic_rx_month + ?, "
                    "traffic_tx_month = traffic_tx_month + ?, traffic_rx_period = traffic_rx_period + ?, "
                    "traffic_tx_period = traffic_tx_period + ?, rf_rx_month = rf_rx_month + ?, "
                    "rf_tx_month = rf_tx_month + ? WHERE device_id = ?",
                    (got.rx_month, got.tx_month, got.rx_period, got.tx_period, got.rf_rx, got.rf_tx, int(dst)))
            self._q("UPDATE device_traffic SET traffic_rx_month = 0, traffic_tx_month = 0, traffic_rx_period = 0, "
                    "traffic_tx_period = 0, rf_rx_month = 0, rf_tx_month = 0 WHERE device_id = ?", (int(src),))

    # ── базы дельт ───────────────────────────────────────────────────────────

    def samples(self) -> dict[int, Sample]:
        return {int(r[0]): Sample(int(r[1]), int(r[2]), str(r[3] or "")) for r in
                self._q("SELECT device_id, last_rx, last_tx, public_key FROM traffic_samples")}

    def samples_put(self, rows: Sequence[tuple[int, int, int, str]], at: str) -> None:
        if not rows:
            return
        with self.tx():
            self._many("INSERT INTO traffic_samples (device_id, last_rx, last_tx, last_update, public_key) "
                       "VALUES (?, ?, ?, ?, ?) ON CONFLICT(device_id) DO UPDATE SET last_rx = excluded.last_rx, "
                       "last_tx = excluded.last_tx, last_update = excluded.last_update, "
                       "public_key = excluded.public_key", [(d, rx, tx, at, pk) for d, rx, tx, pk in rows])

    def rf_samples(self) -> dict[int, tuple[int, int]]:
        return {int(r[0]): (int(r[1]), int(r[2])) for r in
                self._q("SELECT device_id, last_up, last_dn FROM rf_samples")}

    def rf_samples_put(self, rows: Sequence[tuple[int, int, int]], at: str) -> None:
        if not rows:
            return
        with self.tx():
            self._many("INSERT INTO rf_samples (device_id, last_up, last_dn, last_update) VALUES (?, ?, ?, ?) "
                       "ON CONFLICT(device_id) DO UPDATE SET last_up = excluded.last_up, "
                       "last_dn = excluded.last_dn, last_update = excluded.last_update",
                       [(d, up, dn, at) for d, up, dn in rows])

    # ── квота профиля ────────────────────────────────────────────────────────

    def quota(self, profile: int) -> Quota | None:
        r = self._q("SELECT traffic_limit, bonus_bytes, bonus_granted_month, traffic_notified FROM client_quota "
                    "WHERE client_id = ?", (int(profile),)).fetchone()
        if r is None:
            return None
        return Quota(limit=int(r[0]), bonus=int(r[1]), granted=bool(r[2]), marks=_marks(r[3]))

    def quota_limit_put(self, profile: int, limit: int) -> None:
        with self.tx():
            self._q(_QUOTA_ROW, (int(profile),))
            self._q("UPDATE client_quota SET traffic_limit = ? WHERE client_id = ?", (int(limit), int(profile)))

    def bonus_put(self, profile: int, bonus: int, granted: bool) -> None:
        """Добавка месяца; строки квоты нет — добавки и не было, писать нечего."""
        with self.tx():
            self._q("UPDATE client_quota SET bonus_bytes = ?, bonus_granted_month = ? WHERE client_id = ? "
                    "AND (bonus_bytes != ? OR bonus_granted_month != ?)",
                    (int(bonus), int(granted), int(profile), int(bonus), int(granted)))

    def marks_add(self, profile: int, mark: str) -> None:
        """Отметить сказанное за месяц (то же второй раз — ничего)."""
        with self.tx(immediate=True):                    # чтение и запись перечня — под одним замком
            got = self.quota(profile) or NO_QUOTA
            if mark in got.marks:
                return
            self._q(_QUOTA_ROW, (int(profile),))
            self._marks_put(profile, got.marks | {mark})

    def marks_drop(self, profile: int, mark: str) -> None:
        """Снять одну отметку: о новом исчерпании скажут снова."""
        with self.tx(immediate=True):
            got = self.quota(profile)
            if got is None or mark not in got.marks:
                return
            self._marks_put(profile, got.marks - {mark})

    def marks_clear(self, profile: int) -> None:
        with self.tx():
            self._q("UPDATE client_quota SET traffic_notified = '' WHERE client_id = ? AND traffic_notified != ''",
                    (int(profile),))

    def _marks_put(self, profile: int, marks: Iterable[str]) -> None:
        self._q("UPDATE client_quota SET traffic_notified = ? WHERE client_id = ?",
                (",".join(sorted(marks)), int(profile)))

    # ── истории ──────────────────────────────────────────────────────────────

    def quota_archive(self, profile: int, reason: str, at: str) -> None:
        """Снимок квоты в историю; строка квоты остаётся. Строки нет — снимок умолчаний: предела не
        было (так лежала бы строка, заведённая вместе с профилем)."""
        got = self.quota(profile) or NO_QUOTA
        with self.tx():
            self._q("INSERT INTO client_quota_histories (client_id, traffic_limit, bonus_bytes, bonus_granted_month, "
                    "archived_at, close_reason) VALUES (?, ?, ?, ?, ?, ?)",
                    (int(profile), got.limit, got.bonus, int(got.granted), at, reason))

    def device_quota_archive(self, device: int, profile: int | None, limit: int, reason: str, at: str) -> None:
        with self.tx():
            self._q("INSERT INTO device_quota_histories (device_id, client_id, traffic_limit, archived_at, "
                    "close_reason) VALUES (?, ?, ?, ?, ?)", (int(device), profile, int(limit), at, reason))

    def month_archive(self, month: str, owners_of: Mapping[int, int], at: str) -> None:
        """Снимок месяца `month` по каждому устройству перед обнулением; `owners_of` — чьё устройство.
        Нулевые месяцы не пишутся, устройства без владельца — тоже."""
        rows = self._q("SELECT device_id, traffic_rx_month, traffic_tx_month, rf_rx_month, rf_tx_month "
                       "FROM device_traffic").fetchall()
        out = [(int(r[0]), owners_of[int(r[0])], month, int(r[1]), int(r[2]), int(r[3]), int(r[4]), at)
               for r in rows if int(r[0]) in owners_of and (r[1] or r[2] or r[3] or r[4])]
        if not out:
            return
        with self.tx():
            self._many("INSERT INTO traffic_monthly (device_id, client_id, month, rx, tx, rf_rx, rf_tx, archived_at) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", out)

    def month_archive_add(self, month: str, rows: Sequence[tuple[int, int | None, int, int, int, int]],
                          at: str) -> None:
        """Дельты закрытого месяца [(устройство, владелец, rx, tx, rf_rx, rf_tx)] — в его строку архива:
        есть строка устройства и месяца — дописать, нет — завести. Нулевая дельта строки не заводит."""
        for dev, owner, rx, tx, rf_rx, rf_tx in rows:
            if not (rx or tx or rf_rx or rf_tx):
                continue
            with self.tx():
                got = self._q("SELECT id FROM traffic_monthly WHERE device_id = ? AND month = ?",
                              (int(dev), month)).fetchone()
                if got is not None:
                    self._q("UPDATE traffic_monthly SET rx = rx + ?, tx = tx + ?, rf_rx = rf_rx + ?, rf_tx = rf_tx + ? "
                            "WHERE id = ?", (int(rx), int(tx), int(rf_rx), int(rf_tx), int(got[0])))
                else:
                    self._q("INSERT INTO traffic_monthly (device_id, client_id, month, rx, tx, rf_rx, rf_tx, "
                            "archived_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (int(dev), owner, month, int(rx), int(tx), int(rf_rx), int(rf_tx), at))

    def server_rf_archive(self, month: str, rx: int, tx: int, at: str) -> None:
        """Итог трафика сервера через шлюзы за месяц; нулевой месяц не пишется."""
        if not rx and not tx:
            return
        with self.tx():
            self._q("INSERT INTO server_traffic_monthly (month, rf_rx, rf_tx, archived_at) VALUES (?, ?, ?, ?)",
                    (month, int(rx), int(tx), at))

    # ── уход записи и профиля ────────────────────────────────────────────────

    def device_drop(self, device: int) -> None:
        """Строки записи устройства — прочь (у таблиц каскад, но исполнение порта убирает сам)."""
        with self.tx():
            for table in ("device_traffic", "traffic_samples", "rf_samples"):
                self._q(f"DELETE FROM {table} WHERE device_id = ?", (int(device),))

    def quota_drop(self, profile: int) -> None:
        with self.tx():
            self._q("DELETE FROM client_quota WHERE client_id = ?", (int(profile),))


__all__ = ["Counters", "MODULE", "NONE", "NO_QUOTA", "OWNER", "Quota", "Sample", "Store", "table_of"]
