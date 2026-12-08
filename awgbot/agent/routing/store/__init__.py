"""store — хранилище модуля routing: свои таблицы (`schema.py`) и ключи состояния `st_routing`.

Запись идёт в транзакции вызывающего, а вне её — своей под именем модуля: коммит будит такты модулей
выше, назвавших `routing` в `wake`. То же значение второй раз не пишется вовсе: такт живости идёт раз в
десятки секунд и в установившемся состоянии не должен коммитить ничего. Вид транзакции ключа состояния
ставит шов: ключи-данные пишутся транзакцией данных, прочие — счётчиков.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import ContextManager, Final

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.kernel.wholedb import Ro
from awgbot.proto import owners

OWNER: Final = "agent.routing"
MODULE: Final = "routing"

ACTIVE: Final = "routing_active_gateway"
HOLD: Final = "routing_manual_hold"
SWITCHED: Final = "routing_switched_at"
LINK_OK: Final = "routing_link_ok"
LISTS_NEXT: Final = "routing_lists_next"
LISTS_AT: Final = "routing_lists_updated_at"
LISTS_CACHE: Final = "routing_lists_cache"              # последний скачанный общий список, строками
BOOT: Final = "routing_host_boot_id"
INFRA_BAD: Final = "rt_infra_bad"
INFRA_TOLD: Final = "rt_infra_announced"
FEEDS_AT: Final = "gwlink_lan_feeds_at"
FEEDS_MISS: Final = "gwlink_lan_feeds_miss"
DEPLOY: Final = "routing_deploy"                       # развёртывание обвязки: идёт (номер задания) / последний отказ


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


@dataclass(frozen=True)
class SlotRow:
    up: int
    announced: bool
    down_since: str                                      # секунды эпохи; пусто — не лежит


@dataclass(frozen=True)
class SourceRow:
    url: str
    count: int
    bad: str
    err: str
    fails: int
    said: str


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._db: Final = storebase.Store(kernel, module=MODULE)
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        return self._kernel.snapshot()

    def _q(self, sql: str, args: tuple[object, ...] = ()) -> sqlite3.Cursor:
        return self._db.conn().execute(sql, args)

    def _w(self, sql: str, args: tuple[object, ...] = (), *, counters: bool = False) -> int:
        with self._db.tx(counters=True if counters else None) as cur:
            cur.execute(sql, args)
            return int(cur.rowcount)

    # ── ключи состояния ──────────────────────────────────────────────────────
    def get(self, key: str) -> str:
        return self._state.get(key) or ""

    def put(self, key: str, value: str) -> bool:
        return self._state.put(key, value, skip_same=True)

    # ── разрешения ───────────────────────────────────────────────────────────
    def granted(self) -> frozenset[int]:
        return frozenset(int(r[0]) for r in self._q("SELECT profile_id FROM routing_grant"))

    def grant_put(self, profile: int, at: str) -> bool:
        return self._w("INSERT OR IGNORE INTO routing_grant (profile_id, granted_at) VALUES (?, ?)",
                       (int(profile), at)) > 0

    def grant_drop(self, profile: int) -> bool:
        return self._w("DELETE FROM routing_grant WHERE profile_id = ?", (int(profile),)) > 0

    # ── переключатели ────────────────────────────────────────────────────────
    def switches(self) -> dict[int, bool]:
        return {int(r[0]): bool(r[1]) for r in self._q("SELECT device_id, is_on FROM routing_device")}

    def switch_put(self, device: int, on: bool) -> bool:
        """Строка устройства — значение; та же — ничего не пишется."""
        return self._w("INSERT INTO routing_device (device_id, is_on) VALUES (?, ?) ON CONFLICT(device_id) "
                       "DO UPDATE SET is_on = excluded.is_on WHERE is_on != excluded.is_on",
                       (int(device), 1 if on else 0)) > 0

    def switch_drop(self, device: int) -> bool:
        return self._w("DELETE FROM routing_device WHERE device_id = ?", (int(device),)) > 0

    # ── личные списки ────────────────────────────────────────────────────────
    def domains(self, profile: int) -> list[str]:
        return [str(r[0]) for r in self._q(
            "SELECT domain FROM routing_domain WHERE profile_id = ? ORDER BY added_at, domain", (int(profile),))]

    def by_profile(self) -> dict[int, list[str]]:
        out: dict[int, list[str]] = {}
        for r in self._q("SELECT profile_id, domain FROM routing_domain ORDER BY profile_id, added_at, domain"):
            out.setdefault(int(r[0]), []).append(str(r[1]))
        return out

    def domain_add(self, profile: int, domain: str, at: str) -> bool:
        return self._w("INSERT OR IGNORE INTO routing_domain (profile_id, domain, added_at) VALUES (?, ?, ?)",
                       (int(profile), domain, at)) > 0

    def domain_remove(self, profile: int, domain: str) -> bool:
        return self._w("DELETE FROM routing_domain WHERE profile_id = ? AND domain = ?", (int(profile), domain)) > 0

    def domains_clear(self, profile: int) -> int:
        return self._w("DELETE FROM routing_domain WHERE profile_id = ?", (int(profile),))

    def domains_move(self, source: int, target: int) -> None:
        """Список — с профиля на профиль; дубли у получателя не задваиваются."""
        with self._db.tx() as cur:
            cur.execute("INSERT OR IGNORE INTO routing_domain (profile_id, domain, added_at) "
                        "SELECT ?, domain, added_at FROM routing_domain WHERE profile_id = ?",
                        (int(target), int(source)))
            cur.execute("DELETE FROM routing_domain WHERE profile_id = ?", (int(source),))

    # ── живость слотов ───────────────────────────────────────────────────────
    def slot(self, slot: int) -> SlotRow:
        r = self._q("SELECT up_streak, announced, down_since FROM routing_slot WHERE slot_id = ?",
                    (int(slot),)).fetchone()
        return SlotRow(0, False, "") if r is None else SlotRow(int(r[0]), r[1] == "1", str(r[2] or ""))

    def slot_put(self, slot: int, *, up: int | None = None, announced: bool | None = None,
                 down_since: str | None = None) -> None:
        cur = self.slot(slot)
        new = SlotRow(cur.up if up is None else int(up), cur.announced if announced is None else bool(announced),
                      cur.down_since if down_since is None else down_since)
        if new == cur:
            return
        self._w("INSERT INTO routing_slot (slot_id, up_streak, announced, down_since) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(slot_id) DO UPDATE SET up_streak = excluded.up_streak, announced = excluded.announced, "
                "down_since = excluded.down_since",
                (int(slot), new.up, "1" if new.announced else "0", new.down_since), counters=True)

    def slot_drop(self, slot: int) -> None:
        # не счётчики: строку снимает уход слота (снятие, откат нового слота, слияние копии) — это данные
        self._w("DELETE FROM routing_slot WHERE slot_id = ?", (int(slot),))

    # ── слияние восстанавливаемой копии: вторая база — только чтением ────────

    @staticmethod
    def other_grants(other: Ro) -> dict[int, str]:
        """Разрешения второй базы: профиль → момент."""
        return {int(r[0]): str(r[1]) for r in other.rows(("routing_grant",),
                                                          "SELECT profile_id, granted_at FROM routing_grant")}

    @staticmethod
    def other_switches(other: Ro) -> dict[int, bool]:
        return {int(r[0]): bool(r[1]) for r in other.rows(("routing_device",),
                                                           "SELECT device_id, is_on FROM routing_device")}

    @staticmethod
    def other_domains(other: Ro) -> dict[int, list[tuple[str, str]]]:
        """Личные списки второй базы: профиль → (адрес, момент) по порядку."""
        out: dict[int, list[tuple[str, str]]] = {}
        for r in other.rows(("routing_domain",), "SELECT profile_id, domain, added_at FROM routing_domain "
                            "ORDER BY profile_id, added_at, domain"):
            out.setdefault(int(r[0]), []).append((str(r[1]), str(r[2])))
        return out

    @staticmethod
    def other_slots(other: Ro) -> dict[int, SlotRow]:
        return {int(r[0]): SlotRow(int(r[1]), r[2] == "1", str(r[3] or "")) for r in other.rows(
            ("routing_slot",), "SELECT slot_id, up_streak, announced, down_since FROM routing_slot")}

    # ── источники общих списков ──────────────────────────────────────────────
    def source(self, url: str) -> SourceRow:
        r = self._q("SELECT last_count, bad, err, fails, said FROM routing_source WHERE url = ?", (url,)).fetchone()
        if r is None:
            return SourceRow(url, 0, "", "", 0, "")
        return SourceRow(url, int(r[0]), str(r[1] or ""), str(r[2] or ""), int(r[3]), str(r[4] or ""))

    def source_put(self, row: SourceRow) -> None:
        if row == self.source(row.url):
            return
        self._w("INSERT INTO routing_source (url, last_count, bad, err, fails, said) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(url) DO UPDATE SET last_count = excluded.last_count, bad = excluded.bad, "
                "err = excluded.err, fails = excluded.fails, said = excluded.said",
                (row.url, row.count, row.bad, row.err, row.fails, row.said), counters=True)


__all__ = ["ACTIVE", "BOOT", "DEPLOY", "FEEDS_AT", "FEEDS_MISS", "HOLD", "INFRA_BAD", "INFRA_TOLD", "LINK_OK", "LISTS_AT",
           "LISTS_NEXT", "MODULE", "OWNER", "SlotRow", "SourceRow", "Store", "SWITCHED", "table_of"]
