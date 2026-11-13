"""Стенд модуля маршрутизации агента: пустая база ядра с таблицами состояния и
личных списков, часы под рукой теста, подставные соседи — фасад таблицы
транзита и зондов, настройки, слоты, резерв, устройства и профили.

Соседи ведут себя по своему договору ровно настолько, насколько их читает
модуль: слоты, устройства и профили — словари стенда, зонд отвечает вердиктом
слота из `World.probe`, фасад помнит постановки (наборы, цепочку, рубильник,
списки резолвера), настройки — словарь.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from awgbot.agent.kernel import tables
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Events
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.routing.ops import Conf, Ports, ProvisionFailed, Routing

T0 = datetime(2026, 11, 12, 12, 0, 0, tzinfo=STORE_TZ)
ADMIN = 100                                              # профиль администратора
ADMIN_TG = 12345                                         # его аккаунт — адресат уведомлений
PARTICIPANT = 5000                                        # участник профиля N стенда — PARTICIPANT + N

_DOMAINS_DDL = ("CREATE TABLE client_routing_domains (client_id INTEGER NOT NULL, domain TEXT NOT NULL, "
                "added_at TEXT NOT NULL, PRIMARY KEY (client_id, domain))")


class RoutingFailure(Exception):
    """Отказ обвязки на стенде (`RoutingError` фасада)."""


@dataclass
class Gw:
    id: int
    link_if: str
    device_id: int = 1
    mark: int = 0
    preferred: int = 0
    label: str = ""


@dataclass
class Client:
    id: int
    name: str = "P"
    routing_allowed: int = 0
    tg_id: int | None = None


@dataclass
class Dev:
    id: int
    client_id: int
    routing_on: int = 0
    is_gateway: bool = False
    holder_client_id: int | None = None
    holder_tg_id: int | None = None
    twin: int | None = None


@dataclass
class World:
    slots: dict[int, Gw] = field(default_factory=dict)
    clients: dict[int, Client] = field(default_factory=lambda: {ADMIN: Client(ADMIN, "Admin", 0, ADMIN_TG)})
    devs: dict[int, Dev] = field(default_factory=dict)
    admin: int | None = ADMIN
    probe: dict[int, str] = field(default_factory=dict)  # слот → вердикт зонда
    settings: dict[str, Any] = field(default_factory=lambda: {"app.routing.enabled": True,
                                                              "app.routing.failover.standby_probe_minutes": 0,
                                                              "app.routing.probe_idle_multiplier": 0})
    available: bool = True
    calls: list[tuple[Any, ...]] = field(default_factory=list)
    busy: bool = False                                   # замок переключения занят автоматом
    lists: list[Any] = field(default_factory=list)
    replacing: set[int] = field(default_factory=set)
    guest: bool = False                                  # гостевой экземпляр второго сервера

    def calls_of(self, name: str) -> list[tuple[Any, ...]]:
        return [c for c in self.calls if c[0] == name]


class SwitchLock:
    """Замок переключения: пока мир говорит «занят автоматом», рука его не получает."""

    def __init__(self, w: World) -> None:
        self.w = w
        self._lock = threading.RLock()

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        return False if self.w.busy else self._lock.acquire(blocking, timeout)

    def release(self) -> None:
        self._lock.release()

    def __enter__(self) -> Any:
        return self._lock.__enter__()

    def __exit__(self, *exc: Any) -> Any:
        return self._lock.__exit__(*exc)


class Facade:
    RoutingError = RoutingFailure
    PROBE_OK, PROBE_NO_PATH, PROBE_DOWN = "ok", "path", "down"

    def __init__(self, w: World) -> None:
        self.w = w
        self.mutation_lock = threading.RLock()
        self.switch_lock = SwitchLock(w)

    def available(self) -> bool:
        return self.w.available

    def self_check(self) -> tuple[bool, str]:
        return self.w.available, "ок" if self.w.available else "нет"

    def invalidate_self_check(self) -> None:
        self.w.calls.append(("self_check",))

    def switch_active(self, iface: str) -> None:
        self.w.calls.append(("switch_active", iface))

    def set_marking_enabled(self, on: bool) -> None:
        self.w.calls.append(("marking", on))

    def rebuild_chain(self, pairs: Any) -> None:
        self.w.calls.append(("chain", list(pairs)))

    def base_set(self) -> str:
        return "vpn_base"

    def src_all(self) -> str:
        return "rt_src"

    def src_set(self, profile: int) -> str:
        return f"rt_src_u{profile}"

    def user_set(self, profile: int) -> str:
        return f"vpn_u{profile}"

    def snapshot_sets(self, only: Any = None) -> dict[str, Any]:
        return {}

    def ensure_set(self, name: str, kind: str, exists: bool = False) -> None:
        pass

    def replace_members(self, name: str, kind: str, members: Any, current: Any = None) -> None:
        self.w.calls.append(("members", name, list(members)))

    def list_sets(self) -> list[str]:
        return []

    def destroy_set(self, name: str) -> None:
        pass

    def put_domain_lists(self, lists: Any) -> bool:
        self.w.lists = [(name, list(d)) for name, d in lists]
        return True

    def fetch(self, url: str) -> tuple[str | None, str, int]:
        return None, "заглушка", 0

    def ask_dnsmasq(self, server: str, domain: str, timeout: float) -> bool:
        return False

    def probe_gateway(self, targets: Any, port: int = 53, *, timeout: float = 4.0, iface: str = "",
                      mark: Any = None) -> str:
        slot = next((g.id for g in self.w.slots.values() if g.link_if == iface), None)
        return self.w.probe.get(slot, "ok") if slot is not None else "ok"

    def link_handshake_age(self, iface: str = "") -> int | None:
        return 30

    def link_peer_state(self, iface: str = "") -> dict[str, Any] | None:
        return None                                     # счётчиков нет — вердикт активного решает зонд


class Settings:
    def __init__(self, w: World) -> None:
        self.w = w

    def get(self, key: str, default: Any = None) -> Any:
        return self.w.settings.get(key, default)

    def get_bool(self, key: str, default: Any = None) -> bool:
        return bool(self.w.settings.get(key, default))

    def get_int(self, key: str, default: int = 0) -> int:
        return int(self.w.settings.get(key, default))

    def set_value(self, key: str, value: Any) -> None:
        self.w.settings[key] = value


class Host:
    def __init__(self, w: World) -> None:
        self.w = w
        self.provision_refusal = ""

    def listen_addrs(self) -> list[str]:
        return []

    def boot_id(self) -> str:
        return "boot-a"

    def provision(self) -> str:
        if self.provision_refusal:
            raise ProvisionFailed(self.provision_refusal)
        return "link: up"

    def monotonic(self) -> float:
        return 0.0

    def jitter(self, base: float) -> float:
        return float(base)

    def evidence(self, threshold: int) -> Any:
        raise AssertionError("счётчиков линка на стенде нет")


class Slots:
    """Строки слотов — словарь мира; слот по номеру, которого нет, — отказ словами слотов."""

    def __init__(self, w: World) -> None:
        self.w = w

    def preferred(self) -> Gw | None:
        return next((g for g in self.w.slots.values() if g.preferred), None)

    def gateways(self) -> list[Gw]:
        return list(self.w.slots.values())

    def slot(self, slot: int | None) -> Gw:
        if slot is None:
            return next(iter(self.w.slots.values()))
        if int(slot) not in self.w.slots:
            raise ServiceError("no slot")
        return self.w.slots[int(slot)]

    def ensure_policy(self) -> None:
        self.w.calls.append(("ensure_policy",))

    def ping_forget(self, slot: int) -> None:
        pass

    def lan_map_tick(self, slot_policy: bool | None = None) -> None:
        self.w.calls.append(("lan_map", slot_policy))

    def link(self, gw: Gw) -> str:
        return f"slot-{gw.id}"

    def display(self, gw: Gw) -> str:
        return f"slot-{gw.id}"

    def display_h(self, gw: Gw) -> str:
        return f"slot-{gw.id}"

    def card_link(self, gw: Gw) -> str:
        return "card"

    def virtual(self, gw: Gw) -> bool | None:
        return False

    def minus(self, slot: int, rx: int, tx: int) -> tuple[int, int]:
        return rx, tx

    def replacing(self, slot: int | None) -> bool:
        return slot in self.w.replacing


class Reserve:
    def is_spare(self, gw: Any) -> bool | None:
        return False

    def guest_spare(self) -> Any:
        return None

    def peer_slot(self) -> Any:
        return None

    def spare_verdict(self, gw: Any, active: bool) -> str:
        raise AssertionError("запасных слотов на стенде нет")

    def spare_yields(self, akey: Any, ups: dict[Any, int]) -> bool | None:
        return False

    def is_peer_slot(self, gw: Any) -> bool | None:
        return False

    def no_backup_why(self) -> str | None:
        return None

    def peer_name(self) -> str:
        return "Beta"


class Devices:
    def __init__(self, w: World) -> None:
        self.w = w

    def client(self, profile: int) -> Client | None:
        return self.w.clients.get(int(profile))

    def clients(self) -> list[Client]:
        return list(self.w.clients.values())

    def owned(self, profile: int) -> list[Dev]:
        return [d for d in self.w.devs.values() if d.client_id == profile]

    def held(self, profile: int) -> list[Dev]:
        return [d for d in self.w.devs.values() if d.holder_client_id == profile]

    def lent_out(self, profile: int) -> list[Dev]:
        return [d for d in self.owned(profile) if d.holder_client_id]

    def _allowed(self, profile: int, admin: int | None) -> bool:
        c = self.w.clients.get(profile)
        return c is not None and (bool(c.routing_allowed) or c.id == admin)

    def counts(self, profile: int, admin: int | None) -> tuple[int, int]:
        mine = self.subject(profile, admin)
        return sum(1 for d in mine if d.routing_on), len(mine)

    def subject(self, profile: int, admin: int | None) -> list[Dev]:
        self.w.calls.append(("subject_admin", admin))
        return [d for d in self.w.devs.values() if not d.is_gateway and d.twin is None
                and ((d.client_id == profile and not d.holder_client_id) or d.holder_client_id == profile)
                and self._allowed(d.client_id, admin)]

    def active_addresses(self, admin: int | None) -> dict[int, list[str]]:
        return {}

    def allowed_ids(self, admin: int | None) -> list[int]:
        return sorted(c.id for c in self.w.clients.values() if self._allowed(c.id, admin))

    def allow(self, profile: int, allowed: bool) -> None:
        self.w.clients[profile].routing_allowed = 1 if allowed else 0

    def owner_devices_on(self, profile: int) -> None:
        for d in self.owned(profile):
            if not d.is_gateway:
                d.routing_on = 1

    def device(self, device: int) -> Dev | None:
        return self.w.devs.get(int(device))

    def pair(self, dev: Dev) -> list[Dev]:
        return [dev] + [d for d in self.w.devs.values() if d.twin == dev.id]

    def set_on(self, device: int, on: bool) -> None:
        self.w.devs[device].routing_on = 1 if on else 0

    def link(self, client: Client) -> str:
        return f"link-{client.id}"

    def participant(self, profile: int) -> int:
        """Участник профиля стенда — номером профиля сдвинутым на PARTICIPANT; профиля нет — 0."""
        return PARTICIPANT + int(profile) if int(profile) in self.w.clients else 0


class Identity:
    def __init__(self, w: World) -> None:
        self.w = w

    def admin(self) -> Client | None:
        return None if self.w.admin is None else self.w.clients.get(self.w.admin)


class Stand:
    def __init__(self, path: Path) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True) as cur:
            tables.ensure_state(self.kernel.conn())
            tables.ensure_services(self.kernel.conn())
            cur.execute(_DOMAINS_DDL)
        self.at = T0
        self.clock = Clock(now=lambda: self.at)
        self.w = World()
        self.host = Host(self.w)
        self.data = path.parent
        self.ports = Ports(routing=Facade(self.w), settings=Settings(self.w), host=self.host, slots=Slots(self.w),
                           reserve=Reserve(), devices=Devices(self.w), identity=Identity(self.w),
                           conf=lambda: Conf(admin_id=ADMIN_TG, data_dir=self.data, lists_urls=(), enabled=True,
                                             gw_interface="awglink", set_src_prefix="rt_src_u",
                                             set_user_prefix="vpn_u", guest=self.w.guest),
                           denylist=lambda: ["example.org"])
        self.events = Events(self.kernel, clock=self.clock)       # очередь событий стенда (строгая в тестах)
        self.r = Routing(self.kernel, clock=self.clock, ports=self.ports, events=self.events)

    def tick(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)

    def slot(self, n: int, *, preferred: int = 0) -> Gw:
        gw = Gw(n, "awglink" if n == 1 else f"awglink{n}", preferred=preferred, mark=n)
        self.w.slots[n] = gw
        return gw

    def profile(self, pid: int, *, allowed: int = 0, tg: int | None = None) -> Client:
        c = self.w.clients[pid] = Client(pid, f"P{pid}", allowed, tg)
        return c

    def device(self, did: int, owner: int, **kw: Any) -> Dev:
        d = self.w.devs[did] = Dev(did, owner, **kw)
        return d

    def close(self) -> None:
        self.kernel.close()
