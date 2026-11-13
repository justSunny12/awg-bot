"""Стенд модуля канала конфигурации слотов агента: пустая база ядра с таблицами
состояния, часы под рукой теста, подставные соседи — строки слотов и устройства,
почта, резерв, хост, резолвер администратора, настройки.

Соседи ведут себя ровно настолько, насколько их читает модуль: строки слотов и
устройства — словари стенда, исходного конфига линка нет (раздел link не
собирается), пока мир его не назвал, имя хоста, адрес сервера и настройки — поля мира. Шаги, которые прежний слой даёт
подменить (`Hooks`), стенд отдаёт самому модулю — как прежний метод с тем же
именем.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from awgbot.agent.kernel import state, tables
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Events
from awgbot.agent.slots.chan.ops import Chan, DnsError, Ports
from awgbot.agent.updates.fleet.store import Store as FleetStore

T0 = datetime(2026, 11, 12, 12, 0, 0, tzinfo=STORE_TZ)
ADMIN_ID = 12345
PUB = base64.b64encode(b"\xab" * 32).decode()
PUB2 = base64.b64encode(b"\xcd" * 32).decode()


@dataclass
class Gw:
    id: int
    device_id: int
    link_if: str = "awglink"
    link_port: int = 443
    link_cidr: str = "10.99.99.0/30"
    lan_mode: bool = False
    lan_subnets: list[str] = field(default_factory=list)


@dataclass
class Dev:
    id: int
    public_key: str = PUB
    twin_of: int | None = None
    last_handshake: Any = None


@dataclass
class World:
    gws: dict[int, Gw] = field(default_factory=dict)
    devs: dict[int, Dev] = field(default_factory=dict)
    twins: dict[int, Dev] = field(default_factory=dict)
    calls: list[tuple[Any, ...]] = field(default_factory=list)
    has: set[str] = field(default_factory=set)
    hostname: str = "awg-srv"
    smb: bool = False
    dns_installed: bool = True
    dns_alive: bool = True
    dns_refuse: str = ""
    resolver: bool = True
    filter_on: bool = True
    channel_port: int = 8787
    guest: bool = False                                  # гостевой экземпляр второго сервера
    settings_refuse: str = ""                            # запись настроек отказывает этими словами
    updates_forgot: list[int] = field(default_factory=list)
    bot_off: set[int] = field(default_factory=set)       # слоты, у которых администратор убрал бота шлюза
    own_host: str = "vpn.example.org"                    # собственный адрес сервера, как записан
    own_ip: str = ""                                     # он же адресом; пусто — не узнать
    link_sources: dict[str, str] = field(default_factory=dict)   # исходные конфиги линка шлюзовой стороны по интерфейсу
    quorum: dict[int, dict[str, Any]] = field(default_factory=dict)   # раздел quorum документа по слоту (от резерва)
    host_changed: list[Any] = field(default_factory=list)        # реакции на правку адреса сервера в настройках


class Slots:
    def __init__(self, w: World) -> None:
        self.w = w

    def gateway(self, slot: int) -> Gw | None:
        return self.w.gws.get(int(slot))

    def gateways(self) -> list[Gw]:
        return list(self.w.gws.values())

    def device(self, device: int) -> Dev | None:
        return self.w.devs.get(int(device))

    def twin(self, device: int) -> Dev | None:
        return self.w.twins.get(int(device))

    def lan_env(self, gw: Gw) -> dict[str, Any]:
        return {"LAN_MODE": "1" if gw.lan_mode else "0", "LAN_SUBNETS": " ".join(gw.lan_subnets), "RESOLVER": "",
                "PEER_LAN_NETS": ""}

    def ssh_allow(self) -> list[str]:
        return ["10.8.1.2"]

    def uplink_conf(self, dev: Dev) -> str:
        raise RuntimeError("DUMMY: конфига устройства нет")

    def bot_token(self, slot: int) -> str | None:
        return None

    def token_pushed(self, slot: int, token: str) -> bool:
        return False

    def bot_off(self, slot: int) -> bool:
        return int(slot) in self.w.bot_off

    def bot_identity(self, slot: int) -> Any:
        return {"username": "DUMMY_gw_bot"}

    def display(self, gw: Gw) -> str:
        return f"slot-{gw.id}"

    def link(self, gw: Gw) -> str:
        return f"<a>slot-{gw.id}</a>"

    def peer_nets(self, slot: int) -> list[str]:
        return []

    def twinned(self, gw: Gw, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return list(items)

    def claim(self, token: str) -> Any:
        self.w.calls.append(("claim", token))
        return {"gateway": self.w.gws.get(1)}

    def firewall_refresh(self) -> None:
        self.w.calls.append(("firewall",))

    def slot_keys(self, slot: int, *, when: str | None = None, part: str | None = None) -> list[str]:
        names = {"cfg": ["gwcfg_gen", "gwcfg_hash", "gwcfg_ack"],
                 "link": ["gwlink_session", "gwlink_snap", "gwlink_srv_ep"], "fleet": ["gwupd"]}
        return [f"{n}_{int(slot)}" for n in names.get(part or "", [])]

    def channel_touch(self) -> None:
        self.w.calls.append(("touch",))


class Mail:
    def account(self) -> None:
        return None


class Reserve:
    def __init__(self, w: World) -> None:
        self.w = w

    def snapshot_in(self, slot: int, quo: Any) -> None:
        self.w.calls.append(("quo", slot, quo))

    def address_seen(self, gateway: dict[str, Any], seen: str, own: str) -> None:
        self.w.calls.append(("address", gateway, seen, own))

    def section(self, gw: Gw) -> None:
        return None

    def quorum(self, gw: Gw) -> dict[str, Any] | None:
        return self.w.quorum.get(gw.id)


class Backups:
    def __init__(self, w: World) -> None:
        self.w = w

    def event(self, kind: str, slot: int | None = None) -> None:
        self.w.calls.append(("backup", kind, slot))


class Host:
    def __init__(self, w: World) -> None:
        self.w = w

    def link_source(self, link_if: str) -> str:
        if link_if in self.w.link_sources:
            return self.w.link_sources[link_if]
        raise FileNotFoundError(f"/root/gw-{link_if}.conf")

    def live_port(self, gw: Gw) -> int:
        return gw.link_port

    def own_host(self) -> str:
        return self.w.own_host

    def own_ip(self) -> str:
        return self.w.own_ip

    def hostname(self) -> str:
        return self.w.hostname

    def channel_port(self) -> int:
        return self.w.channel_port

    def sent_at(self, ts: Any) -> str:
        return f"sent:{ts}"

    def check_uplink(self, value: dict[str, Any]) -> None:
        pass

    def handshake_age(self, link_if: str) -> int | None:
        return 30

    def fetch(self, url: str) -> tuple[str | None, str, int]:
        return None, "DUMMY: сети нет", 0

    def awg_generation(self) -> Any:
        return 2

    def jitter(self, seconds: float) -> float:
        return seconds

    def feeds(self) -> dict[str, Any]:
        return {}

    def feeds_stamp(self) -> tuple[int, int, int] | None:
        return None

    def feeds_write(self, text: str) -> None:
        self.w.calls.append(("feeds_write", len(text)))


class Dns:
    def __init__(self, w: World) -> None:
        self.w = w

    def admin_installed(self) -> bool:
        return self.w.dns_installed

    def admin_serving(self) -> bool:
        return self.w.dns_installed

    def admin_ensure(self, addr: str) -> None:
        self.w.calls.append(("dns_ensure", addr))

    def admin_records(self, items: list[dict[str, Any]], nets: list[str], feed: str) -> None:
        self.w.calls.append(("records", len(items), feed))
        if self.w.dns_refuse:
            raise DnsError(self.w.dns_refuse)

    def intercept_refresh(self) -> bool:
        return False

    def admin_probe(self) -> bool:
        return self.w.dns_alive

    def admin_addr(self) -> str:
        return "10.8.1.1"

    def resolver_installed(self) -> bool:
        return self.w.resolver

    def resolver_addrs(self) -> list[str]:
        return ["10.8.1.1"]

    def filter_on(self) -> bool:
        return self.w.filter_on

    def tunnel_nets(self) -> list[str]:
        return ["10.8.1.0/24"]


class SettingsRefused(RuntimeError):
    """Запись настроек стенда не удалась (как отказ записи настроек установки)."""


class Site:
    settings_error = SettingsRefused

    def __init__(self, w: World) -> None:
        self.w = w

    def subnet_cidr(self) -> str:
        return "10.8.1.0/24"

    def keepalive(self) -> str:
        return "25"

    def lists_refresh_hours(self) -> int:
        return 6

    def smb_on(self) -> bool:
        return self.w.smb

    def smb_set(self, on: bool) -> None:
        if self.w.settings_refuse:
            raise SettingsRefused(self.w.settings_refuse)
        self.w.smb = on

    def server_host(self) -> str:
        return "vpn.example.org"

    def admin_id(self) -> int:
        return ADMIN_ID

    def routing_enabled(self) -> bool:
        return True

    def smb_fail_pause(self) -> float:
        return 600.0

    def guest(self) -> bool:
        return self.w.guest

    def on_host_change(self, changed: Any) -> None:
        self.w.host_changed.append(changed)


class Hooks:
    """Шаги прежнего слоя — самим модулем (как прежний метод с тем же именем)."""

    def __init__(self, w: World) -> None:
        self.w = w
        self.chan: Chan | None = None

    def _c(self) -> Chan:
        assert self.chan is not None
        return self.chan

    def has(self, name: str) -> bool:
        return name in self.w.has

    def session(self, slot: int) -> dict[str, Any]:
        return self._c().session(slot)

    def snapshot(self, slot: int) -> dict[str, Any]:
        return self._c().snapshot(slot)

    def agent_caps(self, slot: int) -> list[str]:
        return self._c().agent_caps(slot)

    def env(self, gw: Gw) -> dict[str, Any]:
        return self._c().cfg.env(gw)

    def link_conf(self, gw: Gw, env: dict[str, Any]) -> str:
        return self._c().cfg.link_conf(gw, env)

    def link_error(self, slot: int) -> str:
        return self._c().cfg.link_error(slot)

    def mail(self) -> dict[str, Any] | None:
        return self._c().cfg.mail()

    def smb_items(self) -> list[dict[str, Any]]:
        return self._c().smb.items()

    def smb_sync(self, force: bool = False) -> bool:
        return self._c().smb.sync(force)

    def silence_put(self, value: str) -> None:
        self.w.calls.append(("silence", value))
        self._c().store.put("admin_dns_failed_once", value)


class Updates:
    """Набор обновлений — его хранилищем над той же базой, как модуль обновлений."""

    def __init__(self, w: World, kernel: Kernel) -> None:
        self.w = w
        self.store = FleetStore(kernel)

    def forget(self, slot: int) -> None:
        self.w.updates_forgot.append(int(slot))
        self.store.put_dict(f"gwupd_{int(slot)}", {})


class Stand:
    def __init__(self, path: Path) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_state(self.kernel.conn())
            tables.ensure_services(self.kernel.conn())
        self.at = T0
        self.clock = Clock(now=lambda: self.at)
        self.w = World()
        self.hooks = Hooks(self.w)
        self.ports = Ports(slots=Slots(self.w), mail=Mail(), reserve=Reserve(self.w), backups=Backups(self.w),
                           host=Host(self.w), dns=Dns(self.w), site=Site(self.w), hooks=self.hooks,
                           updates=Updates(self.w, self.kernel))
        self.events = Events(self.kernel, clock=self.clock)       # очередь событий стенда (строгая в тестах)
        self.chan = Chan(self.kernel, clock=self.clock, ports=self.ports, events=self.events)
        self.hooks.chan = self.chan

    def tick(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)

    def slot(self, n: int, *, lan: bool = False, subnets: tuple[str, ...] = ()) -> Gw:
        dev = Dev(100 + n, public_key=PUB if n == 1 else PUB2)
        self.w.devs[dev.id] = dev
        gw = Gw(n, dev.id, link_if="awglink" if n == 1 else f"awglink{n}", lan_mode=lan, lan_subnets=list(subnets))
        self.w.gws[n] = gw
        return gw

    def raw(self, key: str) -> str | None:
        return state.get(self.kernel.conn(), key)

    def close(self) -> None:
        self.kernel.close()
