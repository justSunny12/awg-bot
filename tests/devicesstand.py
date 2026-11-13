"""Стенд модуля устройств агента: база ядра с таблицами идентичности, профилей и
устройств из схемы продукта, настоящие идентичность и профили (коды профиля и
передачи достраивают их модули), подставные служба хоста, записи со строкой
счётчиков, слоты шлюзов, переезд, доступ через шлюзы и блокировки.

Кто есть на стенде с самого начала: служебный профиль и администратор —
участник с ролью (`telegram:1`) и его профиль `admin_profile` (без предела
мест). Людей заводят тесты: `user` — профиль с предъявленным приглашением.

Порядок с ядром виден по журналу `calls`: каждое обращение к службе хоста и
к записям — строкой, с отметкой, держался ли в этот момент замок правок
конфигов интерфейсов.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from awgbot.agent.devices.ops import Devices, Pool, Ports, Refused, Taken
from awgbot.agent.devices.store import Store
from awgbot.agent.identity.ops import Identity
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.users.ops import Users
from awgbot.infra.db.schema import ddl
from tests.identstand import T0, tg
from tests.usersstand import Profiles, schema as users_schema

_TABLES = ("devices", "devices_histories", "device_friend_histories")
PREFIX = "192.0.2"


def schema(kernel: Kernel) -> None:
    users_schema(kernel)
    with kernel.tx(immediate=True):
        for stmt in ddl.statements():
            if any(f"CREATE TABLE IF NOT EXISTS {t} (" in stmt for t in _TABLES):
                kernel.conn().execute(stmt)


class Lock:
    def __init__(self, calls: list[tuple[object, ...]]) -> None:
        self.held = False
        self.calls = calls

    @contextmanager
    def lock(self) -> Iterator[None]:
        self.calls.append(("lock",))
        self.held = True
        try:
            yield
        finally:
            self.held = False
            self.calls.append(("unlock",))


@dataclass
class Host:
    """Пиры по интерфейсам: ключ → (общий ключ, адрес, интерфейс). `refuse_add`,
    `refuse_remove` — ключи, на которых служба хоста отказывает."""
    lock: Lock
    calls: list[tuple[object, ...]]
    peers: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    occupied_live: set[str] = field(default_factory=set)
    refuse_add: set[str] = field(default_factory=set)
    refuse_remove: set[str] = field(default_factory=set)
    unblocked: list[str] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)
    n: int = 0

    def keypair(self) -> tuple[str, str]:
        self.n += 1
        return f"DUMMY-priv-{self.n}", f"DUMMY-pub-{self.n}"

    def psk(self) -> str:
        return "DUMMY-psk"

    def occupied(self) -> set[str]:
        self.calls.append(("occupied", self.lock.held))
        return set(self.occupied_live)

    def iface(self, raw: str) -> str:
        return raw or "awg0"

    def peer_add(self, public_key: str, preshared_key: str, address: str, iface: str | None = None) -> None:
        self.calls.append(("peer_add", public_key, iface, self.lock.held))
        if public_key in self.refuse_add:
            raise Refused("DUMMY-host-says-no")
        self.peers[public_key] = (preshared_key, address, iface or "awg0")

    def peer_remove(self, public_key: str, iface: str) -> None:
        self.calls.append(("peer_remove", public_key, iface))
        if public_key in self.refuse_remove:
            raise Refused("DUMMY-host-says-no")
        self.peers.pop(public_key, None)

    def block(self, address: str) -> None:
        self.calls.append(("block", address, self.lock.held))
        self.blocked.append(address)

    def unblock(self, address: str) -> None:
        self.unblocked.append(address)


class LegacyRefusal(Exception):
    """Отказ прежнего слоя: решения пишет второй сервер пары."""


class Rows:
    """Записи устройств — хранилищем модуля; строка счётчиков стенду не нужна.
    `taken` — следующая запись не принимается (`refused` — следованием)."""

    def __init__(self, kernel: Kernel, calls: list[tuple[object, ...]], lock: Lock) -> None:
        self.store = Store(kernel)
        self.calls = calls
        self.lock = lock
        self.taken: str | None = None
        self.refused = False
        self.dropped: list[tuple[int, str | None]] = []
        self.rebased: list[int] = []

    def new(self, profile: int, name: str, public_key: str, preshared_key: str, address: str,
            private_key: str | None, iface: str, blocked: int = 0, twin_of: int | None = None) -> int:
        self.calls.append(("rows.new", public_key, self.lock.held))
        if self.taken is not None:
            text, self.taken = self.taken, None
            raise Taken(text, LegacyRefusal(text) if self.refused else None)
        with self.store.tx():
            return self.store.insert(profile, name, private_key, public_key, preshared_key, address, blocked, iface,
                                     twin_of, T0.isoformat())

    def rebase(self, device: int) -> None:
        self.calls.append(("rows.rebase", device))
        self.rebased.append(device)

    def drop(self, device: int, reason: str | None) -> None:
        self.calls.append(("rows.drop", device, reason))
        self.dropped.append((device, reason))
        with self.store.tx():
            self.store.delete(device)


@dataclass
class Gateways:
    slots: set[int] = field(default_factory=set)
    trust: set[str] = field(default_factory=set)

    def devices(self) -> set[int]:
        return set(self.slots)

    def trusted(self) -> set[str]:
        return set(self.trust)


class Migration:
    """Окно переезда: двойник рождается записью на интерфейсе `awg1` со ссылкой
    на старую; `broken` — двойник не родится."""

    def __init__(self, rows: Rows) -> None:
        self.rows = rows
        self.window = False
        self.restart = False
        self.broken = False

    def running(self) -> bool:
        return self.window

    def visible(self) -> bool:
        return self.window

    def restart_pending(self) -> bool:
        return self.restart

    def twin(self, device: int) -> int:
        if self.broken:
            raise RuntimeError("DUMMY-twin-broken")
        src = self.rows.store.get(device)
        assert src is not None
        return self.rows.new(int(src["client_id"]), str(src["name"]), f"DUMMY-twin-{device}", "DUMMY-psk",
                             f"198.51.100.{device}", "DUMMY-twin-priv", "awg1", twin_of=device)


@dataclass
class Routing:
    syncs: int = 0

    def sync(self) -> None:
        self.syncs += 1


@dataclass
class Blocks:
    """`owes` — причины, с которыми рождается новое устройство профиля."""
    inherited: list[int] = field(default_factory=list)
    owes: dict[int, list[str]] = field(default_factory=dict)
    moved: list[tuple[int, list[str]]] = field(default_factory=list)

    def device_inherit(self, device: int) -> list[str]:
        self.inherited.append(device)
        return []

    def owed(self, profile: int) -> list[str]:
        return list(self.owes.get(profile, []))

    def device_moved(self, device: int, donor: list[str]) -> list[str]:
        self.moved.append((device, list(donor)))
        return []


@dataclass
class Traffic:
    """Пределы трафика устройств: `limits` — кому какой поставлен; `refuse` — отказ записи."""
    calls: list[tuple[object, ...]]
    limits: dict[int, int] = field(default_factory=dict)
    refuse: Exception | None = None

    def limit_device_put(self, device: int, limit: int) -> None:
        self.calls.append(("traffic.limit", device, int(limit)))
        if self.refuse is not None:
            raise self.refuse
        self.limits[device] = int(limit)


class _UserDevices:
    """Устройства для модуля профилей — тем же модулем устройств."""

    def __init__(self, stand: DevicesStand) -> None:
        self.stand = stand

    def of_profile(self, profile: int) -> list[int]:
        return [d.id for d in self.stand.devices.list(profile, limit=1000).items]

    def held(self, holder: int) -> list[int]:
        return [d.id for d in self.stand.devices.held(holder)]

    def remove(self, device: int):
        return self.stand.devices.remove(device)

    def rehome(self, device: int, profile: int) -> None:
        self.stand.devices.rehome(device, profile)


class DevicesStand:
    def __init__(self, path: Path) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        schema(self.kernel)
        self.at = T0
        self.actor: str | None = "telegram:1"
        clock = self.clock = Clock(now=lambda: self.at)
        self.calls: list[tuple[object, ...]] = []
        self.lock = Lock(self.calls)
        self.host = Host(self.lock, self.calls)
        self.rows = Rows(self.kernel, self.calls, self.lock)
        self.gateways = Gateways()
        self.migration = Migration(self.rows)
        self.routing = Routing()
        self.blocks = Blocks()
        self.pool = Pool(prefix=PREFIX, start=2, end=20)
        self.ports = Ports(host=self.host, mutations=self.lock, rows=self.rows, gateways=self.gateways,
                           migration=self.migration, routing=self.routing, pool=lambda: self.pool,
                           unknown=lambda address: f"DUMMY-unknown {address}")
        self.ident = Identity(self.kernel, clock=clock, actor=lambda: self.actor,
                              completes={"profile": lambda c: self.users.claimed(c),
                                         "holder": lambda c: self.devices.claimed(c)},
                              profiled=lambda p: self.users.of_participant(p).own is not None)
        self.users = Users(self.kernel, clock=clock, identity=self.ident, devices=_UserDevices(self),
                           blocks=self.blocks, profiles=Profiles(self.kernel), actor=lambda: self.actor)
        self.traffic = Traffic(self.calls)
        self.devices = Devices(self.kernel, clock=clock, identity=self.ident, users=self.users, blocks=self.blocks,
                               ports=self.ports, actor=lambda: self.actor, limit=self.traffic.limit_device_put)
        self.ident.admin_put([tg(1, "Анна")])
        self.admin_profile = self.users.admin_ensure().id
        self.store = Store(self.kernel)

    # ── люди и устройства ────────────────────────────────────────────────────
    def claim(self, code: str, subject: int | str, label: str = "") -> object:
        prev = self.actor
        self.actor = f"telegram:{subject}"
        try:
            return self.ident.claim(code, label)
        finally:
            self.actor = prev

    def user(self, subject: int, name: str = "Вера", limit: int = 3) -> int:
        created = self.users.create(name, limit)
        self.claim(created.invite.code, subject)
        return created.profile.id

    def key_of(self, device: int) -> str:
        row = self.store.get(device)
        assert row is not None
        return str(row["public_key"])

    def rows_of(self, sql: str, args: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
        return [tuple(r) for r in self.kernel.conn().execute(sql, args)]

    def close(self) -> None:
        self.kernel.close()
