"""Стенд модуля трафика агента: база со схемой (строки профилей и устройств —
затем, чтобы у счётчиков были владельцы по внешним ключам), часы под рукой
теста и подставные порты — хост, устройства, переезд, линки, профили,
причины блокировки, журнал пары. Порты записывают, что у них просили."""
from __future__ import annotations

import base64
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.traffic.ops import Conf, Dev, Peer, Ports, Prof, Traffic

T0 = datetime(2026, 11, 15, 12, 0, 0, tzinfo=STORE_TZ)
GB = 1024 ** 3


def key(n: int) -> str:
    """Заглушка ключа по форме WireGuard."""
    return base64.b64encode(bytes([n % 256]) * 32).decode()


@dataclass
class RfImage:
    handle: int = 40
    counters: dict[str, int] = field(default_factory=dict)


class Host:
    def __init__(self) -> None:
        self.dump: dict[str, Peer] = {}
        self.rf: RfImage | None = None
        self.rf_error = ""
        self.sync_error = ""
        self.syncs: list[tuple[Any, list[str], list[tuple[int, str]], str]] = []
        self.boot = "boot-A"
        self.inside: Any = None                          # что сделать посреди дампа

    def peers(self) -> list[Peer]:
        if self.inside is not None:
            self.inside()
        return list(self.dump.values())

    def rf_read(self) -> tuple[Any, str]:
        return (None, self.rf_error) if self.rf_error else (self.rf, "")

    def rf_sync(self, state: Any, links: list[str], devices: list[tuple[int, str]], pair_peer4: str) -> str:
        self.syncs.append((state, list(links), list(devices), pair_peer4))
        return self.sync_error

    def rf_names(self, device: int) -> tuple[str, str]:
        return f"d{device}_up", f"d{device}_dn"

    def boot_id(self) -> str:
        return self.boot


class Devices:
    def __init__(self) -> None:
        self.rows: dict[int, Dev] = {}
        self.handshakes: list[list[tuple[int, int]]] = []

    def all(self) -> list[Dev]:
        return list(self.rows.values())

    def of_profile(self, profile: int, all_rows: bool) -> list[Dev]:
        mine = [d for d in self.rows.values() if d.profile == profile]
        if all_rows:
            return mine
        return [d for d in mine if d.device not in {x.twin_of for x in mine}]

    def pair(self, device: int) -> list[Dev]:
        dev = self.rows.get(device)
        if dev is None:
            return []
        if dev.twin_of is not None:
            return [dev] + [self.rows[dev.twin_of]]
        return [dev] + [d for d in self.rows.values() if d.twin_of == device]

    def rf_devices(self) -> list[tuple[int, str]]:
        return [(d.device, f"192.0.2.{d.device}") for d in self.rows.values() if not d.gateway]

    def handshakes_put(self, rows: list[tuple[int, int]]) -> None:
        self.handshakes.append(list(rows))
        for device, value in rows:
            self.rows[device] = replace(self.rows[device], last_handshake=value)


class Migration:
    def __init__(self) -> None:
        self.on = False
        self.claimed: set[int] = set()

    def running(self) -> bool:
        return self.on

    def first_handshake(self, device: int, value: int) -> bool:
        if device in self.claimed:
            return False
        self.claimed.add(device)
        return True


class Links:
    def __init__(self) -> None:
        self.links: list[str] = []
        self.peer4 = ""
        self.on = False

    def rf_links(self) -> list[str]:
        return list(self.links)

    def pair_peer4(self) -> str:
        return self.peer4

    def rf_on(self) -> bool:
        return self.on


class Profiles:
    def __init__(self) -> None:
        self.rows: dict[int, Prof] = {}

    def get(self, profile: int) -> Prof | None:
        return self.rows.get(profile)

    def owners(self) -> list[Prof]:
        return list(self.rows.values())


class Blocks:
    """Причины на целях; вызов, ничего не изменивший, — `False`, как у модуля блокировок."""

    def __init__(self) -> None:
        self.device: set[tuple[int, str]] = set()
        self.profile: set[tuple[int, str]] = set()
        self.calls: list[tuple[str, int, str, bool]] = []

    def device_put(self, device: int, reason: str, on: bool) -> bool:
        self.calls.append(("device", device, reason, on))
        return self._put(self.device, (device, reason), on)

    def profile_put(self, profile: int, reason: str, on: bool) -> bool:
        self.calls.append(("profile", profile, reason, on))
        return self._put(self.profile, (profile, reason), on)

    @staticmethod
    def _put(where: set[tuple[int, str]], item: tuple[int, str], on: bool) -> bool:
        if (item in where) == on:
            return False
        (where.add if on else where.discard)(item)
        return True


class Journal:
    def __init__(self) -> None:
        self.ops: list[tuple[str, dict[str, Any]]] = []
        self.counts: list[tuple[Any, ...]] = []

    def op(self, name: str, args: Any) -> None:
        self.ops.append((name, dict(args)))

    def count(self, rows: Any) -> None:
        self.counts.extend(rows)


class _JournalPort:
    def __init__(self, j: Journal) -> None:
        self._j = j

    def op(self, name: str, args: Any) -> None:
        self._j.op(name, args)

    def counts(self, rows: Any) -> None:
        self._j.count(rows)


class Stand:
    def __init__(self, path: Path) -> None:
        from awgbot.infra.db import Database
        self.db = Database(str(path))
        self.db.init_schema()
        self.at = T0
        self.host, self.devices, self.migration = Host(), Devices(), Migration()
        self.links, self.profiles, self.blocks, self.journal = Links(), Profiles(), Blocks(), Journal()
        self.conf = Conf(warn_percent=80, bonus=0, tell_bonus=True, tell_over=True, online_seconds=300)
        self.clock = Clock(now=lambda: self.at)
        self.traffic = self.module()

    def module(self, kernel: Any = None) -> Traffic:
        """Ещё один модуль над той же базой и теми же портами (`kernel` — своё ядро на тот же файл)."""
        ports = Ports(host=self.host, devices=self.devices, migration=self.migration, links=self.links,
                      profiles=self.profiles, blocks=self.blocks, journal=_JournalPort(self.journal),
                      conf=lambda: self.conf)
        return Traffic(kernel or self.db._kernel, clock=self.clock, ports=ports)

    def close(self) -> None:
        self.db.close()

    def tick(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)

    # ── мир ──────────────────────────────────────────────────────────────────
    def profile(self, name: str = "p", *, limit: int = 0, admin: bool = False, active: bool = True) -> int:
        pid = self.db.create_client(name, 5, "2026-11-01T00:00:00+03:00", "2026-12-01T00:00:00+03:00",
                                    f"DUMMY-{name}", traffic_limit=limit)
        self.profiles.rows[pid] = Prof(profile=pid, active=active, admin=admin)
        return pid

    def device(self, profile: int, *, limit: int = 0, twin_of: int | None = None, gateway: bool = False,
               holder: int | None = None) -> int:
        n = len(self.devices.rows) + 1
        did = self.db.create_device(profile, f"d{n}", key(n), key(200 + n), f"192.0.2.{n + 1}",
                                    traffic_limit=limit, twin_of=twin_of)
        self.devices.rows[did] = Dev(device=did, profile=profile, public_key=key(n), twin_of=twin_of,
                                     gateway=gateway, holder=holder, last_handshake=None)
        return did

    def peer(self, device: int, rx: int, tx: int, *, hs: int | None = None, probe: bool = False) -> None:
        pub = self.devices.rows[device].public_key
        self.host.dump[pub] = Peer(public_key=pub, rx=rx, tx=tx, last_handshake=hs, probe=probe)

    def use(self, device: int, rx: int, tx: int = 0) -> None:
        """Расход месяца устройства прямо в счётчиках."""
        with self.db._kernel.tx():
            self.db._kernel.conn().execute(
                "UPDATE device_traffic SET traffic_rx_month = ?, traffic_tx_month = ? WHERE device_id = ?",
                (rx, tx, device))

    # ── чтение ───────────────────────────────────────────────────────────────
    def row(self, device: int) -> dict[str, Any]:
        r = self.db._kernel.conn().execute("SELECT * FROM device_traffic WHERE device_id = ?", (device,)).fetchone()
        return dict(r)

    def quota(self, profile: int) -> dict[str, Any]:
        r = self.db._kernel.conn().execute("SELECT * FROM client_quota WHERE client_id = ?", (profile,)).fetchone()
        return dict(r)

    def rows(self, sql: str, args: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
        return [tuple(r) for r in self.db._kernel.conn().execute(sql, args)]

    def state(self, k: str) -> str | None:
        return self.db.get_state(k)
