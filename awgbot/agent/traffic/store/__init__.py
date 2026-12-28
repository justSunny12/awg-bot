"""store — хранилище модуля traffic: счётчики и пределы устройств, расход снятых устройств профиля, квота профиля,
базы дельт опроса, истории, ключи учёта `st_traffic`.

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
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State, table_of
from awgbot.agent.kernel.wholedb import Ro, Row

OWNER: Final = "agent.traffic"
MODULE: Final = "traffic"

_COLS: Final = ("traffic_limit, traffic_rx_month, traffic_tx_month, traffic_rx_period, traffic_tx_period, "
                "rf_rx_month, rf_tx_month, last_handshake, slot_left_month")


@dataclass(frozen=True)
class Counters:
    """Строка счётчиков устройства; `handshake` — последнее рукопожатие (unix), `None` — не было; `slot_left` — в этом
    месяце вышло из слота шлюза (стоит ли в слоте сейчас — знает модуль устройств)."""
    limit: int = 0
    rx_month: int = 0
    tx_month: int = 0
    rx_period: int = 0
    tx_period: int = 0
    rf_rx: int = 0
    rf_tx: int = 0
    handshake: int | None = None
    slot_left: bool = False

    @property
    def used(self) -> int:
        """Расход месяца против предела — в обе стороны."""
        return self.rx_month + self.tx_month


NONE: Final = Counters()


@dataclass(frozen=True)
class Gone:
    """Расход, оставшийся профилю от снятых: `devices` — в его счёте и пределе, `gateways` (снятые шлюзы) — нет."""
    devices: Counters = NONE
    gateways: Counters = NONE


NO_GONE: Final = Gone()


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
                    handshake=int(hs) if hs else None, slot_left=bool(r["slot_left_month"]))


def _marks(csv: object) -> frozenset[str]:
    return frozenset(x for x in str(csv or "").split(",") if x.strip())


def _slots(ids: Sequence[int]) -> str:
    return ", ".join("?" for _ in ids)


_ROW: Final = "INSERT OR IGNORE INTO device_traffic (device_id) VALUES (?)"
_QUOTA_ROW: Final = "INSERT OR IGNORE INTO client_quota (client_id) VALUES (?)"


_MINE: Final = ("device_traffic", "client_traffic", "client_quota")
_COUNTER_COLS: Final = _COLS
_QUOTA_COLS: Final = "traffic_limit, bonus_bytes, bonus_granted_month, traffic_notified"
_GONE_COLS: Final = ("gone_rx_month, gone_tx_month, gone_rx_period, gone_tx_period, gone_rf_rx_month, gone_rf_tx_month, "
                     "gone_gw_rx_month, gone_gw_tx_month, gone_gw_rf_rx_month, gone_gw_rf_tx_month")

class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._db: Final = storebase.Store(kernel, module=MODULE)
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    def tx(self, *, immediate: bool = False, counters: bool | None = None) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate, counters=counters)

    def snapshot(self) -> ContextManager[None]:
        return self._kernel.snapshot()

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
        """(месяц ↓ от устройств, месяц ↑ к устройствам, через шлюзы от, через шлюзы к) по всем строкам, снятые
        устройства и шлюзы профилей — в счёте."""
        r = self._q("SELECT COALESCE(SUM(a), 0), COALESCE(SUM(b), 0), COALESCE(SUM(c), 0), COALESCE(SUM(d), 0) FROM ("
                    "SELECT traffic_rx_month a, traffic_tx_month b, rf_rx_month c, rf_tx_month d FROM device_traffic "
                    "UNION ALL SELECT gone_rx_month + gone_gw_rx_month, gone_tx_month + gone_gw_tx_month, "
                    "gone_rf_rx_month + gone_gw_rf_rx_month, gone_rf_tx_month + gone_gw_rf_tx_month "
                    "FROM client_traffic)").fetchone()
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

    def limit_put(self, device: int, limit: int) -> None:
        with self.tx():
            self._q(_ROW, (int(device),))
            self._q("UPDATE device_traffic SET traffic_limit = ? WHERE device_id = ?", (int(limit), int(device)))

    def month_zero(self) -> None:
        """Обнулить месячные счётчики всех устройств, снятых устройств и снятых шлюзов профилей; с ними — отметки
        выхода из слота: они о том же месяце. Стоящему в слоте отметка не нужна — она ляжет при выходе."""
        with self.tx():
            self._q("UPDATE client_traffic SET gone_rx_month = 0, gone_tx_month = 0, gone_rf_rx_month = 0, "
                    "gone_rf_tx_month = 0 WHERE gone_rx_month != 0 OR gone_tx_month != 0 OR gone_rf_rx_month != 0 "
                    "OR gone_rf_tx_month != 0")
            self._q("UPDATE client_traffic SET gone_gw_rx_month = 0, gone_gw_tx_month = 0, gone_gw_rf_rx_month = 0, "
                    "gone_gw_rf_tx_month = 0 WHERE gone_gw_rx_month != 0 OR gone_gw_tx_month != 0 "
                    "OR gone_gw_rf_rx_month != 0 OR gone_gw_rf_tx_month != 0")
            if self._q("SELECT 1 FROM device_traffic WHERE traffic_rx_month != 0 OR traffic_tx_month != 0 "
                       "OR rf_rx_month != 0 OR rf_tx_month != 0 OR slot_left_month != 0 LIMIT 1").fetchone():
                self._q("UPDATE device_traffic SET traffic_rx_month = 0, traffic_tx_month = 0, "
                        "rf_rx_month = 0, rf_tx_month = 0, slot_left_month = 0")

    def slot_left(self, device: int) -> None:
        """Отметить выход из слота шлюза в этом месяце. Строки нет — заводится: расход может прийти и после выхода."""
        with self.tx():
            self._q(_ROW, (int(device),))
            self._q("UPDATE device_traffic SET slot_left_month = 1 WHERE device_id = ?", (int(device),))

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
        окна переезда размазано по паре, и снятие записи без сложения унесло бы его часть. Отметка выхода из слота — тоже: устройство одно. Строку `src`
        вызывающий снимает следом — обнулять её незачем."""
        got = self.counters([src]).get(int(src))
        if got is None or src == dst:
            return
        with self.tx():
            self._q(_ROW, (int(dst),))
            self._q("UPDATE device_traffic SET traffic_rx_month = traffic_rx_month + ?, "
                    "traffic_tx_month = traffic_tx_month + ?, traffic_rx_period = traffic_rx_period + ?, "
                    "traffic_tx_period = traffic_tx_period + ?, rf_rx_month = rf_rx_month + ?, "
                    "rf_tx_month = rf_tx_month + ?, slot_left_month = MAX(slot_left_month, ?) WHERE device_id = ?",
                    (got.rx_month, got.tx_month, got.rx_period, got.tx_period, got.rf_rx, got.rf_tx,
                     int(got.slot_left), int(dst)))

    # ── снятые устройства профиля ────────────────────────────────────────────

    def gone(self, profile: int) -> Gone:
        """Расход, оставшийся профилю от его снятых устройств и снятых шлюзов (строки нет — нули)."""
        r = self._q(f"SELECT {_GONE_COLS} FROM client_traffic WHERE client_id = ?", (int(profile),)).fetchone()
        if r is None:
            return NO_GONE
        return Gone(devices=Counters(rx_month=int(r[0]), tx_month=int(r[1]), rx_period=int(r[2]), tx_period=int(r[3]),
                                     rf_rx=int(r[4]), rf_tx=int(r[5])),
                    gateways=Counters(rx_month=int(r[6]), tx_month=int(r[7]), rf_rx=int(r[8]), rf_tx=int(r[9])))

    def gone_add(self, profile: int, got: Counters) -> None:
        """Прибавить профилю расход снимаемого устройства; нечего прибавлять — строка не заводится."""
        row = (got.rx_month, got.tx_month, got.rx_period, got.tx_period, got.rf_rx, got.rf_tx)
        if not any(row):
            return
        with self.tx():
            self._q("INSERT OR IGNORE INTO client_traffic (client_id) VALUES (?)", (int(profile),))
            self._q("UPDATE client_traffic SET gone_rx_month = gone_rx_month + ?, gone_tx_month = gone_tx_month + ?, "
                    "gone_rx_period = gone_rx_period + ?, gone_tx_period = gone_tx_period + ?, "
                    "gone_rf_rx_month = gone_rf_rx_month + ?, gone_rf_tx_month = gone_rf_tx_month + ? "
                    "WHERE client_id = ?", (*row, int(profile)))

    def gone_gateway_add(self, profile: int, got: Counters) -> None:
        """Прибавить профилю месяц снимаемого шлюза; нечего прибавлять — строка не заводится."""
        row = (got.rx_month, got.tx_month, got.rf_rx, got.rf_tx)
        if not any(row):
            return
        with self.tx():
            self._q("INSERT OR IGNORE INTO client_traffic (client_id) VALUES (?)", (int(profile),))
            self._q("UPDATE client_traffic SET gone_gw_rx_month = gone_gw_rx_month + ?, "
                    "gone_gw_tx_month = gone_gw_tx_month + ?, gone_gw_rf_rx_month = gone_gw_rf_rx_month + ?, "
                    "gone_gw_rf_tx_month = gone_gw_rf_tx_month + ? WHERE client_id = ?", (*row, int(profile)))

    def gone_period_zero(self, profile: int) -> None:
        with self.tx():
            self._q("UPDATE client_traffic SET gone_rx_period = 0, gone_tx_period = 0 WHERE client_id = ? "
                    "AND (gone_rx_period != 0 OR gone_tx_period != 0)", (int(profile),))

    def gone_drop(self, profile: int) -> None:
        with self.tx():
            self._q("DELETE FROM client_traffic WHERE client_id = ?", (int(profile),))

    # ── базы дельт ───────────────────────────────────────────────────────────

    def samples(self) -> dict[int, Sample]:
        return {int(r[0]): Sample(int(r[1]), int(r[2]), str(r[3] or "")) for r in
                self._q("SELECT device_id, last_rx, last_tx, public_key FROM traffic_samples")}

    def samples_put(self, rows: Sequence[tuple[int, int, int, str]]) -> None:
        if not rows:
            return
        with self.tx():
            self._many("INSERT INTO traffic_samples (device_id, last_rx, last_tx, public_key) "
                       "VALUES (?, ?, ?, ?) ON CONFLICT(device_id) DO UPDATE SET last_rx = excluded.last_rx, "
                       "last_tx = excluded.last_tx, public_key = excluded.public_key", rows)

    def rf_samples(self) -> dict[int, tuple[int, int]]:
        return {int(r[0]): (int(r[1]), int(r[2])) for r in
                self._q("SELECT device_id, last_up, last_dn FROM rf_samples")}

    def rf_samples_put(self, rows: Sequence[tuple[int, int, int]]) -> None:
        if not rows:
            return
        with self.tx():
            self._many("INSERT INTO rf_samples (device_id, last_up, last_dn) VALUES (?, ?, ?) "
                       "ON CONFLICT(device_id) DO UPDATE SET last_up = excluded.last_up, last_dn = excluded.last_dn",
                       rows)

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
        Нулевые месяцы не пишутся, устройства без владельца — тоже. Снятые устройства профиля — одной строкой без
        номера устройства, его снятые шлюзы — второй такой же."""
        rows = self._q("SELECT device_id, traffic_rx_month, traffic_tx_month, rf_rx_month, rf_tx_month "
                       "FROM device_traffic").fetchall()
        out: list[tuple[object, ...]] = [
            (int(r[0]), owners_of[int(r[0])], month, int(r[1]), int(r[2]), int(r[3]), int(r[4]), at)
            for r in rows if int(r[0]) in owners_of and (r[1] or r[2] or r[3] or r[4])]
        gone = self._q("SELECT client_id, gone_rx_month, gone_tx_month, gone_rf_rx_month, gone_rf_tx_month "
                       "FROM client_traffic UNION ALL SELECT client_id, gone_gw_rx_month, gone_gw_tx_month, "
                       "gone_gw_rf_rx_month, gone_gw_rf_tx_month FROM client_traffic").fetchall()
        out += [(None, int(r[0]), month, int(r[1]), int(r[2]), int(r[3]), int(r[4]), at)
                for r in gone if r[1] or r[2] or r[3] or r[4]]
        if not out:
            return
        with self.tx():
            self._many("INSERT INTO traffic_monthly (device_id, client_id, month, rx, tx, rf_rx, rf_tx, archived_at) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", out)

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

    # ── слияние восстанавливаемой копии: вторая база — только чтением ────────

    @staticmethod
    def other_counters(other: Ro, device: int) -> Row | None:
        return other.one(_MINE, f"SELECT {_COUNTER_COLS} FROM device_traffic WHERE device_id = ?", (device,))

    @staticmethod
    def other_quota(other: Ro, profile: int) -> Row | None:
        return other.one(_MINE, f"SELECT {_QUOTA_COLS} FROM client_quota WHERE client_id = ?", (profile,))

    @staticmethod
    def other_gone(other: Ro, profile: int) -> Row | None:
        return other.one(_MINE, f"SELECT {_GONE_COLS} FROM client_traffic WHERE client_id = ?", (profile,))

    def counters_set(self, device: int, row: Row | None) -> None:
        """Строка счётчиков устройства — заменой строкой второй базы; там её нет — нет и здесь."""
        self._q("DELETE FROM device_traffic WHERE device_id = ?", (device,))
        if row is not None:
            self._q(f"INSERT INTO device_traffic (device_id, {_COUNTER_COLS}) VALUES (?{', ?' * len(row)})",
                    (device, *row))

    def samples_drop(self, device: int) -> None:
        """Базы опроса и учёта через шлюзы записи — прочь: первый опрос заведёт их заново, как новой записи."""
        self._q("DELETE FROM traffic_samples WHERE device_id = ?", (device,))
        self._q("DELETE FROM rf_samples WHERE device_id = ?", (device,))

    def quota_set(self, profile: int, row: Row | None) -> None:
        self._q("DELETE FROM client_quota WHERE client_id = ?", (profile,))
        if row is not None:
            self._q(f"INSERT INTO client_quota (client_id, {_QUOTA_COLS}) VALUES (?{', ?' * len(row)})",
                    (profile, *row))

    def gone_set(self, profile: int, row: Row | None) -> None:
        self._q("DELETE FROM client_traffic WHERE client_id = ?", (profile,))
        if row is not None:
            self._q(f"INSERT INTO client_traffic (client_id, {_GONE_COLS}) VALUES (?{', ?' * len(row)})",
                    (profile, *row))


__all__ = ["Counters", "Gone", "MODULE", "NONE", "NO_GONE", "NO_QUOTA", "OWNER", "Quota", "Sample", "Store"]
