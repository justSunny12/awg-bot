"""Стенд модуля переезда профилей агента: пустая база ядра с таблицами состояния, часы
под рукой теста и подставные соседи — устройства с когортой в памяти, пиры
интерфейсов, адрес в ядре, резолвер, SSH-доступ, слоты, резерв, поколение ядра,
служба хоста, настройки и шаги, которые прежний слой даёт подменить.

Соседи пишут в общий журнал `calls` (что и в каком порядке звал модуль); отказы
задаются полями: `refuse_add` — пир не встаёт (исключением «фасада», не модуля),
`refuse_remove`, `refuse_dump`, `refuse_retire` — отказы, которые модуль ловит,
`conflict` — база не принимает строку двойника, `refusal` — что ответит резерв на
этот отказ, `away` — чьи пользователи у второго сервера пары (шаг резерва `away`).
"""
from __future__ import annotations

import contextlib
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

from awgbot.agent.kernel import state, tables
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.migration.ops import Conflict, HostError, Migration, Ports

T0 = datetime(2026, 11, 11, 12, 0, 0, tzinfo=STORE_TZ)
NEW_IF = "awg1"


class FacadeDown(Exception):
    """Отказ «фасада», который модуль не ловит: уходит вызывающему как есть."""


@dataclass
class Dev:
    id: int
    client_id: int
    name: str
    iface: str = ""
    twin_of: int | None = None
    private_key: str = "DUMMY-priv"
    public_key: str = ""
    last_handshake: int = 0
    block_reason: int = 0
    routing_on: int = 0
    traffic_limit: Any = None
    friend_status: str = ""
    friend_tg_id: int | None = None
    holder_client_id: int | None = None
    address: str = ""


@dataclass
class Client:
    id: int
    name: str
    tg_id: int | None


@dataclass
class World:
    calls: list[tuple[Any, ...]] = field(default_factory=list)
    devices: dict[int, Dev] = field(default_factory=dict)
    clients: dict[int, Client] = field(default_factory=dict)
    cohort: set[int] = field(default_factory=set)
    dump: list[dict[str, Any]] = field(default_factory=list)
    refuse_add: bool = False
    refuse_remove: bool = False
    refuse_dump: bool = False
    refuse_retire: bool = False
    conflict: bool = False
    refusal: BaseException | None = None
    away: bool = False                           # мои пользователи у второго сервера пары
    guest: bool = False                          # это гостевой экземпляр
    target: int = 0
    applied: int = 0
    available: bool = True
    running: bool | None = None                  # None — как у модуля; иначе подмена прежнего слоя
    in_lock: bool = False
    gate: threading.Event | None = None          # резолвер ждёт его на включении (замок рычага)
    entered: threading.Event = field(default_factory=threading.Event)


class _Devices:
    def __init__(self, w: World) -> None:
        self.w = w

    def service_client_id(self) -> Any:
        return 0

    def all(self) -> list[Dev]:
        return list(self.w.devices.values())

    def of_profile(self, profile: int) -> list[Dev]:
        return [d for d in self.w.devices.values() if d.client_id == profile]

    def device(self, device: int) -> Dev | None:
        return self.w.devices.get(device)

    def client(self, profile: int) -> Client | None:
        return self.w.clients.get(profile)

    def cohort_ids(self) -> set[int]:
        return set(self.w.cohort)

    def cohort_set(self, ids: list[int]) -> None:
        self.w.cohort = set(ids)

    def cohort_clear(self) -> None:
        self.w.calls.append(("cohort_clear",))
        self.w.cohort = set()

    def twins_by_origin(self) -> dict[int, int]:
        return {d.twin_of: d.id for d in self.w.devices.values() if d.twin_of is not None}

    def twin_duplicates(self) -> dict[int, list[int]]:
        return {}

    def ensure_twin_unique(self) -> None:
        pass

    def pending_twins(self) -> list[Dev]:
        return [d for d in self.w.devices.values() if d.twin_of is not None and not d.last_handshake]

    def claim_first_handshake(self, device: int, ts: Any) -> bool:
        d = self.w.devices[device]
        if d.last_handshake:
            return False
        d.last_handshake = int(ts)
        return True

    def allocate_ip(self, *, subnet_prefix: str, occupied_extra: Any, start_host: int, end_host: Any) -> str:
        return f"{subnet_prefix}.{start_host + len(self.w.devices)}"

    def create_twin(self, profile: int, name: str, public_key: str, psk: str, address: str, *, private_key: str,
                    traffic_limit: Any, iface: str, twin_of: int, block_reason: int) -> int:
        if self.w.conflict:
            cause = ValueError("UNIQUE constraint failed: devices.twin_of")
            raise Conflict(str(cause), cause)
        new = max(self.w.devices, default=0) + 1
        self.w.devices[new] = Dev(new, profile, name, iface=iface, twin_of=twin_of, public_key=public_key,
                                  block_reason=block_reason, address=address, traffic_limit=traffic_limit)
        self.w.calls.append(("create", twin_of, self.w.in_lock))
        return new

    def update(self, device: int, **fields: Any) -> None:
        for k, v in fields.items():
            setattr(self.w.devices[device], k, v)

    def delete(self, device: int, archive_reason: str | None) -> None:
        self.w.calls.append(("delete", device, archive_reason))
        self.w.devices.pop(device, None)

    def set_holder(self, device: int, holder: Any) -> None:
        self.w.devices[device].holder_client_id = holder

    def move_friend(self, source: int, target: int) -> None:
        self.w.calls.append(("move_friend", source, target))

    def merge_traffic(self, source: int, target: int) -> None:
        self.w.calls.append(("merge", source, target))

    def transaction(self) -> Any:
        return contextlib.nullcontext()


class _Peers:
    def __init__(self, w: World) -> None:
        self.w = w

    @contextlib.contextmanager
    def _lock(self) -> Iterator[None]:
        self.w.in_lock = True
        try:
            yield
        finally:
            self.w.in_lock = False

    def mutation_lock(self) -> Any:
        return self._lock()

    def iface_of(self, raw: Any) -> str:
        return str(raw or "awg0")

    def occupied(self, iface: str) -> set[str]:
        return set()

    def keypair(self) -> tuple[str, str]:
        return "DUMMY-priv", f"DUMMY-pub-{len(self.w.devices)}"

    def psk(self, iface: str) -> str:
        return "DUMMY-psk"

    def server_params(self, iface: str) -> dict[str, Any]:
        return {"listen_port": "51821"}

    def add(self, public_key: str, psk: str, address: str, iface: str) -> None:
        if self.w.refuse_add:
            raise FacadeDown("no interface")
        self.w.calls.append(("add", public_key, iface))

    def remove(self, public_key: str, iface: str) -> None:
        if self.w.refuse_remove:
            raise HostError("no link")
        self.w.calls.append(("remove", public_key, iface))

    def dump(self, iface: str) -> list[dict[str, Any]]:
        if self.w.refuse_dump:
            raise HostError("no answer")
        return list(self.w.dump)


class _Gate:
    def __init__(self, w: World) -> None:
        self.w = w

    def close(self, address: str) -> None:
        self.w.calls.append(("close", address))

    def open(self, address: str) -> None:
        self.w.calls.append(("open", address))


class _Resolver:
    def __init__(self, w: World) -> None:
        self.w = w

    def on_start(self, prefix: str) -> Any:
        self.w.calls.append(("dns_start", prefix))
        if self.w.gate is not None:
            self.w.entered.set()
            assert self.w.gate.wait(5)
        return ""

    def on_cancel(self) -> Any:
        self.w.calls.append(("dns_cancel",))

    def on_promote(self, prefix: str) -> Any:
        self.w.calls.append(("dns_promote", prefix))


class _Ssh:
    def __init__(self, w: World) -> None:
        self.w = w

    def reconcile(self) -> Any:
        self.w.calls.append(("ssh",))


class _Slots:
    def __init__(self, w: World) -> None:
        self.w = w

    def by_device(self, device: int) -> Any:
        return None

    def move(self, slot: int, device: int) -> None:
        self.w.calls.append(("slot_move", slot, device))

    def device_moved(self, slot: int, old_public_key: str, new_public_key: str) -> None:
        self.w.calls.append(("slot_moved", slot))


class _Reserve:
    def __init__(self, w: World) -> None:
        self.w = w

    def refuse_if_away(self) -> None:
        self.w.calls.append(("away?",))

    def away(self) -> bool:
        return self.w.away

    def peer(self) -> str:
        return "DUMMY-peer"

    def refusal(self, error: BaseException) -> BaseException | None:
        return self.w.refusal


class _Generation:
    def __init__(self, w: World) -> None:
        self.w = w

    def target(self) -> int:
        return self.w.target

    def applied(self) -> int:
        return self.w.applied

    def protocol_id(self) -> str:
        return "DUMMY-proto"

    def write_state(self, **fields: int) -> None:
        self.w.calls.append(("generation", tuple(sorted(fields.items()))))


class Host:
    def __init__(self, w: World) -> None:
        self.w = w

    def define(self, iface: str, prefix: str, port: int | None) -> str:
        self.w.calls.append(("define", iface, prefix, port))
        return "LISTEN_PORT=51821\n"

    def retire(self, iface: str) -> None:
        if self.w.refuse_retire:
            raise HostError("host service away")
        self.w.calls.append(("retire", iface))

    def awg_prune(self) -> tuple[bool, str]:
        return True, "pruned"

    def conf_names(self, conf_dir: str) -> set[str] | None:
        return {"awg0"}

    def conf_texts(self, conf_dir: str) -> str:
        return "Address = 10.8.1.1/24\n"

    def conf_unlink(self, conf_dir: str, iface: str) -> None:
        self.w.calls.append(("unlink", iface))


class _Setup:
    def __init__(self, w: World) -> None:
        self.w = w
        self.values: dict[str, Any] = {}

    def migration_interface(self) -> str:
        return NEW_IF if self.w.available else ""

    def migration_subnet_prefix(self) -> str:
        return "10.9.1" if self.w.available else ""

    def awg_dir(self) -> str:
        return "/nonexistent-awg"

    def awg_interface(self) -> str:
        return "awg0"

    def subnet_prefix(self) -> str:
        return "10.8.1"

    def server_port(self) -> Any:
        return 51820

    def ip_host_start(self) -> Any:
        return 2

    def ip_host_end(self) -> Any:
        return 254

    def set_value(self, key: str, value: Any) -> Any:
        self.values[key] = value
        return [key]

    def get_int(self, key: str, default: int) -> int:
        return default

    def guest(self) -> bool:
        return self.w.guest


class _Hooks:
    def __init__(self, st: "Stand") -> None:
        self.st = st

    def available(self) -> bool:
        return self.st.mig.available()

    def running(self) -> bool:
        w = self.st.w
        return self.st.mig.running() if w.running is None else w.running

    def blocked_reason(self) -> str:
        return self.st.mig.blocked_reason()

    def retire_interface(self, iface: str) -> None:
        Migration.retire_interface(self.st.host, iface)

    def prune_old_kernel_builds(self) -> None:
        self.st.w.calls.append(("prune",))

    def promote(self) -> str:
        return self.st.mig.promote()


class Stand:
    def __init__(self, path: Path) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_state(self.kernel.conn())
        self.at = T0
        self.clock = Clock(now=lambda: self.at)
        self.kinds: list[str] = []
        self.kernel.on_commit(self.kinds.append)
        self.w = World()
        self.host = Host(self.w)
        self.setup = _Setup(self.w)
        self.ports = Ports(devices=_Devices(self.w), peers=_Peers(self.w), gate=_Gate(self.w),
                           resolver=_Resolver(self.w), sshaccess=_Ssh(self.w), slots=_Slots(self.w),
                           reserve=_Reserve(self.w), generation=_Generation(self.w), host=self.host,
                           setup=self.setup, hooks=_Hooks(self))
        self.mig = Migration(self.kernel, clock=self.clock, ports=self.ports)

    def device(self, client: int, name: str, *, seen_days: float | None = 0, **kw: Any) -> Dev:
        new = max(self.w.devices, default=0) + 1
        hs = 0 if seen_days is None else int((self.at - timedelta(days=seen_days)).timestamp())
        dev = Dev(new, client, name, public_key=f"DUMMY-old-{new}", last_handshake=hs, **kw)
        self.w.devices[new] = dev
        self.w.clients.setdefault(client, Client(client, f"p{client}", 7000 + client))
        return dev

    def twin_of(self, origin: int) -> Dev:
        return next(d for d in self.w.devices.values() if d.twin_of == origin)

    def key(self, key: str) -> str | None:
        return state.get(self.kernel.conn(), key)

    def plant(self, key: str, value: str) -> None:
        with self.kernel.tx():
            state.put(self.kernel.conn(), key, value)

    def close(self) -> None:
        self.kernel.close()
