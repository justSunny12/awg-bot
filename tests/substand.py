"""Стенд модуля подписок агента: пустая база ядра с таблицами срока, отсрочки,
приостановки и их историй, часы и актор под рукой теста, подставные соседи.

Соседи записывают каждое обращение — с отметкой, шло ли оно внутри
транзакции ядра: так видно, что причина на профиле легла одной записью со
строкой приостановки, а причины на устройствах — после неё.

Причины блокировки стенд держит сам (множества слов по профилю и устройству):
устройство «открыто», когда у него не осталось ни одной.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.subscription.ops import Conf, Dev, Facts, Ports, Subscription
from awgbot.infra.db.schema.ddl import SCHEMA
from awgbot.util import timeutil

T0 = datetime(2026, 11, 11, 12, 0, 0, tzinfo=STORE_TZ)
DAY = 86400
TABLES = ("client_subscription", "client_grace", "client_pause", "client_pause_histories",
          "client_grace_histories", "client_subscription_histories")
CONF = Conf(kinds=("day", "week", "month", "year", "never"), thresholds=(43200, 20160, 10080, 1440, 120),
            grace_days=14, pause_year_days=28, pause_month_days=2)


def _ddl() -> list[str]:
    """Таблицы модуля — теми же операторами, что у схемы базы; профили — заглушкой
    (на неё ссылаются внешние ключи)."""
    out = ["CREATE TABLE clients (id INTEGER PRIMARY KEY)"]
    for name in TABLES:
        m = re.search(rf"CREATE TABLE IF NOT EXISTS {name} \(.*?\n\);", SCHEMA, re.S)
        assert m is not None, name
        out.append(m.group(0))
    return out


class _Profiles:
    def __init__(self, stand: "Stand") -> None:
        self._s = stand

    def facts(self, profile: int) -> Facts | None:
        f = self._s.profiles.get(profile)
        if f is None:
            return None
        return replace(f, paused="paused" in self._s.profile_reasons.get(profile, set()))

    def owners(self) -> list[Facts]:
        out = [self.facts(p) for p in sorted(self._s.profiles, key=lambda p: self._s.profiles[p].name.lower())]
        return [f for f in out if f is not None and not f.service]


class _Devices:
    def __init__(self, stand: "Stand") -> None:
        self._s = stand

    def _dev(self, device: int) -> Dev:
        reasons = self._s.device_reasons.setdefault(device, set())
        return Dev(device=device, holder=self._s.holders.get(device),
                   traffic=bool(reasons & {"traffic_device", "traffic_profile"}), blocked=bool(reasons))

    def of(self, profile: int) -> list[Dev]:
        return [self._dev(d) for d in self._s.devices.get(profile, [])]

    def get(self, device: int) -> Dev | None:
        return self._dev(device) if any(device in ds for ds in self._s.devices.values()) else None


class _Blocks:
    def __init__(self, stand: "Stand") -> None:
        self._s = stand

    def profile_put(self, profile: int, reason: str, on: bool) -> bool:
        self._s.calls.append(("profile_put", profile, reason, on, self._s.in_tx()))
        return self._apply(self._s.profile_reasons.setdefault(profile, set()), reason, on)

    def profile_mark(self, profile: int, reason: str, on: bool) -> None:
        self._s.calls.append(("profile_mark", profile, reason, on, self._s.in_tx()))
        self._apply(self._s.profile_reasons.setdefault(profile, set()), reason, on)

    def device_put(self, device: int, reason: str, on: bool) -> bool:
        self._s.calls.append(("device_put", device, reason, on, self._s.in_tx()))
        return self._apply(self._s.device_reasons.setdefault(device, set()), reason, on)

    @staticmethod
    def _apply(reasons: set[str], reason: str, on: bool) -> bool:
        had = reason in reasons
        if on:
            reasons.add(reason)
        else:
            reasons.discard(reason)
        return had != on


class _Traffic:
    def __init__(self, stand: "Stand") -> None:
        self._s = stand

    def period_reset(self, profile: int) -> None:
        self._s.calls.append(("period_reset", profile, "", True, self._s.in_tx()))


class _Codes:
    def __init__(self) -> None:
        self.n = 0

    def new(self) -> str:
        self.n += 1
        return f"DUMMY{self.n:03d}"


class Stand:
    def __init__(self, path: Path, *, tz: Any = STORE_TZ) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            for sql in _ddl():
                self.kernel.conn().execute(sql)
        self.tz = tz
        self.at = T0.astimezone(tz)
        self.actor: str | None = None
        self.roles: list[str] = []
        self.conf = CONF
        self.profiles: dict[int, Facts] = {}
        self.devices: dict[int, list[int]] = {}
        self.holders: dict[int, int] = {}
        self.profile_reasons: dict[int, set[str]] = {}
        self.device_reasons: dict[int, set[str]] = {}
        self.calls: list[tuple[str, int, str, bool, bool]] = []
        self.codes = _Codes()
        ports = Ports(profiles=_Profiles(self), devices=_Devices(self), blocks=_Blocks(self), traffic=_Traffic(self),
                      codes=self.codes, conf=lambda: self.conf)
        clock = Clock(now=lambda: self.at,
                      add_period=lambda at, kind, extra: timeutil.add_period(at, kind, extra_seconds=extra))
        self.sub = Subscription(self.kernel, clock=clock, ports=ports, actor=lambda: self.actor,
                                who=lambda: list(self.roles))

    # ── время ────────────────────────────────────────────────────────────────
    def tick(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)

    def moment(self, at: datetime | None = None) -> str:
        return (at or self.at).astimezone(STORE_TZ).isoformat(timespec="seconds")

    def in_tx(self) -> bool:
        return getattr(self.kernel._txl, "depth", 0) > 0

    # ── люди и устройства ────────────────────────────────────────────────────
    def profile(self, pid: int, name: str, *, kind: str | None = "month", days: float | None = 30,
                start_days_ago: float = 0, status: str = "active", service: bool = False, active: bool = True,
                balance: int = 0, devices: tuple[int, ...] = (), held: dict[int, int] | None = None) -> int:
        """Профиль с периодом: начался `start_days_ago` дней назад, кончится через
        `days` дней от «сейчас» (`None` — без срока)."""
        self.profiles[pid] = Facts(profile=pid, name=name, service=service, active=active, paused=False)
        self.devices[pid] = list(devices)
        for dev, holder in (held or {}).items():
            self.holders[dev] = holder
        start = self.moment(self.at - timedelta(days=start_days_ago)) if kind is not None else None
        end = self.moment(self.at + timedelta(days=days)) if days is not None and kind is not None else None
        with self.kernel.tx():
            c = self.kernel.conn()
            c.execute("INSERT INTO clients (id) VALUES (?)", (pid,))
            c.execute("INSERT INTO client_subscription (client_id, period_start, period_end, period_kind, status) "
                      "VALUES (?, ?, ?, ?, ?)", (pid, start, end, kind, status))
            if balance:
                c.execute("INSERT INTO client_pause (client_id, pause_balance_days) VALUES (?, ?)", (pid, balance))
        return pid

    def sql(self, sql: str, args: tuple[object, ...] = ()) -> None:
        with self.kernel.tx():
            self.kernel.conn().execute(sql, args)

    # ── чтение ───────────────────────────────────────────────────────────────
    def row(self, table: str, pid: int) -> sqlite3.Row | None:
        row: sqlite3.Row | None = self.kernel.conn().execute(
            f"SELECT * FROM {table} WHERE client_id = ?", (pid,)).fetchone()
        return row

    def count(self, table: str, pid: int | None = None) -> int:
        if pid is None:
            return int(self.kernel.conn().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        return int(self.kernel.conn().execute(f"SELECT COUNT(*) FROM {table} WHERE client_id = ?",
                                              (pid,)).fetchone()[0])

    def dump(self) -> dict[str, list[tuple[object, ...]]]:
        return {t: [tuple(r) for r in self.kernel.conn().execute(f"SELECT * FROM {t} ORDER BY 1")] for t in TABLES}

    def end(self, pid: int) -> datetime | None:
        row = self.row("client_subscription", pid)
        return None if row is None or row["period_end"] is None else datetime.fromisoformat(row["period_end"])

    def close(self) -> None:
        self.kernel.close()
