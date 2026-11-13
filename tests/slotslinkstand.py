"""Стенд модулей слотов сервера агента (линк, пометка, смена ключей, адреса в туннеле,
VPN-транзит, бот шлюза): пустая база ядра с таблицами состояния, часы под рукой
теста, подставные соседи — строки слотов и устройств, хост, настройки, соседние
области.

Соседи ведут себя по своему договору ровно настолько, насколько их читает
модуль: строки — словари стенда, скрипт линка помнит режимы и отказывает по имени
режима, подпись claim — словарь «токен → тело», тело link_next — из отпечатка
стенда. Шаги, которые прежний слой даёт подменить (`Hooks`), стенд отдаёт самим
модулям — как прежний слой, где переходник зовёт модуль; состав слотов для
автомата, активный слот и переключение — модулю маршрутизации, собранному над той
же базой и миром стенда (живость слотов он берёт из мира, как отвечают соседи).
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from awgbot.agent.kernel import state, tables
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Events
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.routing.ops import Ports as RoutingPorts
from awgbot.agent.routing.ops import Routing
from awgbot.agent.slots.lanmap.ops import LanMap
from awgbot.agent.slots.link.ops import HostError, Link, Ports, ScriptError
from awgbot.agent.slots.mark.ops import Mark
from awgbot.agent.slots.peers.ops import Peers
from awgbot.agent.slots.rekey.ops import Rekey
from awgbot.agent.slots.token.ops import Token
from awgbot.domain.services.agentports_slots_link import _Lan

T0 = datetime(2026, 11, 12, 12, 0, 0, tzinfo=STORE_TZ)
ADMIN = 100                                              # профиль администратора
ADMIN_TG = 12345
SERVER_BOT = "111111111"                                 # номер бота сервера в его токене
LINKS = {1: ("awglink", 443, "10.99.99.0/30"), 2: ("awglink2", 8443, "10.99.99.4/30"),
         3: ("awglink3", 9443, "10.99.99.8/30")}


@dataclass
class Gw:
    id: int
    device_id: int
    link_if: str
    link_port: int
    link_cidr: str
    preferred: int = 0
    lan_subnets: list[str] = field(default_factory=list)
    label: str = ""
    created_at: str = "2026-11-01T10:00:00+03:00"
    lan_mode: int = 0


@dataclass
class Dev:
    id: int
    client_id: int
    name: str
    public_key: str = "DUMMY-PUB"
    private_key: str | None = "DUMMY-KEY"
    is_gateway: bool = False


@dataclass
class Profile:
    id: int


@dataclass
class World:
    gws: dict[int, Gw] = field(default_factory=dict)
    devs: dict[int, Dev] = field(default_factory=dict)
    admin: Profile | None = field(default_factory=lambda: Profile(ADMIN))
    calls: list[tuple[Any, ...]] = field(default_factory=list)
    fail: dict[str, str] = field(default_factory=dict)  # режим скрипта линка → его отказ
    claims: dict[str, dict[str, Any]] = field(default_factory=dict)   # токен claim → подписанное тело
    sessions: set[int] = field(default_factory=set)      # слоты на связи
    outdated: set[int] = field(default_factory=set)      # слоты с агентом без смены ключей каналом
    dead: set[int] = field(default_factory=set)          # слоты, недоступные по окну живости
    fleet_running: bool = False
    joins: dict[int, dict[str, Any]] = field(default_factory=dict)
    tokens: dict[int, str] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)
    switch_lock: Any = field(default_factory=threading.Lock)
    switch_wait: float = 2.0
    guest: bool = False                                  # гостевой экземпляр второго сервера
    caps: dict[int, list[str]] = field(default_factory=dict)   # возможности шлюза слота, если не прежние

    def calls_of(self, name: str) -> list[tuple[Any, ...]]:
        return [c for c in self.calls if c[0] == name]


class Rows:
    def __init__(self, w: World) -> None:
        self.w = w

    def gateways(self) -> list[Gw]:
        return sorted(self.w.gws.values(), key=lambda g: (-g.preferred, g.id))

    def gateway(self, slot: int) -> Gw | None:
        return self.w.gws.get(int(slot))

    def gateway_by_device(self, device: int) -> Gw | None:
        return next((g for g in self.w.gws.values() if g.device_id == int(device)), None)

    def gateway_add(self, device: int, link_if: str, port: int, cidr: str, *, slot_id: int) -> Gw:
        gw = Gw(int(slot_id), int(device), link_if, int(port), cidr, preferred=0 if self.w.gws else 1)
        self.w.gws[gw.id] = gw
        return gw

    def gateway_update(self, slot: int, **fields: Any) -> None:
        for k, v in fields.items():
            setattr(self.w.gws[int(slot)], k, v)

    def gateway_set_preferred(self, slot: int | None) -> None:
        for g in self.w.gws.values():
            g.preferred = int(g.id == slot)

    def gateway_delete(self, slot: int) -> None:
        self.w.gws.pop(int(slot), None)

    def get_device(self, device: int) -> Dev | None:
        return self.w.devs.get(int(device))

    def get_device_by_pubkey(self, pub: str) -> Dev | None:
        return next((d for d in self.w.devs.values() if d.public_key == pub), None)

    def list_devices(self, profile: int) -> list[Dev]:
        return [d for d in self.w.devs.values() if d.client_id == profile]

    def admin_device_addresses(self, admin: int) -> list[str]:
        return []

    def device_names_by_address(self, addrs: list[str]) -> dict[str, str]:
        return {}

    def archived_device_names_by_address(self, addrs: list[str]) -> dict[str, str]:
        return {}


class Host:
    def __init__(self, w: World) -> None:
        self.w = w

    def link_script(self, mode: str, env: dict[str, Any] | None) -> None:
        self.w.calls.append(("link", mode, dict(env or {})))
        if mode in self.w.fail:
            raise ScriptError(self.w.fail[mode])

    def read_server_params(self) -> dict[str, Any]:
        return {"obfuscation": {"I1": ""}}

    def switch_lock(self) -> Any:
        return self.w.switch_lock

    def mutation_lock(self) -> Any:
        return threading.RLock()

    def switch_active(self, link_if: str) -> None:
        self.w.calls.append(("switch_active", link_if))

    def peer_endpoint(self, link_if: str) -> str | None:
        return "203.0.113.50"

    def ping_peer(self, link_if: str) -> float | None:
        return 12.0

    def handshake_age(self, link_if: str) -> int | None:
        return 30

    def ensure_policy(self, *args: Any) -> None:
        self.w.calls.append(("ensure_policy", *args))

    def drop_slot_policy(self, slot: int, link_if: str) -> None:
        self.w.calls.append(("drop_slot_policy", slot, link_if))

    def invalidate_self_check(self) -> None:
        self.w.calls.append(("invalidate_self_check",))

    def ensure_slot_policy(self, slot: int, link_if: str, via: Any) -> None:
        self.w.calls.append(("ensure_slot_policy", slot, link_if))

    def ensure_mss_clamp(self, link_if: str) -> None:
        pass

    def lanmap_entry(self, slot: int, link_if: str, real: str, twin: str) -> Any:
        return (slot, link_if, real, twin)

    def lanmap_render(self, entries: list[Any], space: str, prefixes: dict[int, str]) -> str:
        return "\n".join(str(e) for e in entries)

    def lanmap_put(self, entries: list[Any], space: str, prefixes: dict[int, str]) -> bool:
        return False

    def lanmap_present(self) -> bool:
        return True

    def lanmap_table(self) -> str:
        return "awg_lan_map"

    def lanmap_log_prefix(self) -> str:
        return "lanmap:"

    def slot_mark(self, slot: int) -> int:
        return 1 << (int(slot) + 1)

    def dns_intercept_addr(self) -> str:
        return ""

    def admin_dns_addr(self) -> str:
        return ""

    def resolver_private(self, addr: str) -> bool:
        return False

    def resolver_installed(self) -> bool:
        return False

    def nft_enabled(self) -> bool:
        return True

    def link_conf_exists(self, link_if: str) -> bool:
        return False

    def link_up(self, link_if: str) -> bool:
        return True

    def link_conf_params(self, link_if: str) -> tuple[int, str]:
        raise AssertionError("стенд не читает конфиги линка")

    def link_pubs(self, link_if: str) -> tuple[str, str]:
        return f"DUMMY-GW-{link_if}", "DUMMY-VPS"

    def dns_for(self, iface: str) -> tuple[str, str]:
        return "", ""

    def uplink_conf(self, conf: str) -> str:
        return conf

    def sign_verify(self, privkey: str, token: str) -> dict[str, Any]:
        if token not in self.w.claims or not privkey.endswith(str(self.w.claims[token]["slot"])):
            raise ValueError("подпись не та")
        return dict(self.w.claims[token])

    def channel_key(self, privkey: str) -> bytes:
        return privkey.encode()

    def jitter(self, base: float, frac: float) -> float:
        return float(base)


class Setup:
    def __init__(self, w: World) -> None:
        self.w = w

    def admin_id(self) -> int:
        return ADMIN_TG

    def gw_interface(self) -> str:
        return "awglink"

    def gateways_max(self) -> int:
        return 3

    def link_ports(self) -> list[int]:
        return [p for _i, p, _c in LINKS.values()]

    def link_cidrs(self) -> list[str]:
        return [c for _i, _p, c in LINKS.values()]

    def routing_enabled(self) -> bool:
        return True

    def fwmark(self) -> int:
        return 1

    def client_subnets(self) -> list[tuple[str, str]]:
        return [("10.8.0.0/24", "awg0")]

    def keepalive(self) -> str:
        return "25"

    def own_host(self) -> str:
        return "vpn-server.example.org"

    def server_token(self) -> str:
        return f"{SERVER_BOT}:DUMMY-SERVER-TOKEN-xxxxxxxxxxxxxx"

    def smb_tunnel(self) -> bool:
        return bool(self.w.settings.get("app.routing.smb_tunnel"))

    def smb_tunnel_off(self) -> None:
        self.w.settings["app.routing.smb_tunnel"] = False

    def routing_off(self) -> None:
        self.w.settings["app.routing.enabled"] = False

    def guest(self) -> bool:
        return self.w.guest


class Neighbors:
    """Соседние области: ответы из мира стенда, действия — в журнал вызовов."""

    def __init__(self, w: World) -> None:
        self.w = w

    def has(self, name: str) -> bool:
        return name in {"gwjoin", "gwjoin_card", "fleet_running", "smb_tunnel_sync", "backup_event_mark",
                        "_reserve_after_gateway_change", "gwlink_snapshot", "gateway_i1_line"}

    def __getattr__(self, name: str) -> Any:
        # действия соседей, которых тест не разбирает, — в журнал вызовов
        def act(*args: Any, **kw: Any) -> None:
            self.w.calls.append((name, *args))
        return act

    def bot_username(self) -> str:
        return "DUMMY_bot"

    def link(self, ref: str, label: str) -> str:
        return f"[{label}]({ref})"

    def admin_client(self) -> Profile | None:
        return self.w.admin

    def rt_unavailable(self, slot: int) -> bool:
        return int(slot) in self.w.dead

    def rt_bad_ticks(self, slot: int) -> int:
        return 0

    def rt_up_streak(self) -> int:
        return 3

    def rt_hold_key(self) -> str:
        return "routing_manual_hold"

    def routing_link_ok(self) -> bool:
        return True

    def gwlink_snapshot(self, slot: int) -> dict[str, Any]:
        return {}

    def gwlink_session(self, slot: int) -> Any:
        return {"sid": "DUMMY"} if int(slot) in self.w.sessions else None

    def gwlink_agent_caps(self, slot: int) -> list[str]:
        return list(self.w.caps.get(int(slot), ["cfg1", "rekey2"]))

    def gwlink_agent_outdated(self, slot: int) -> bool:
        return int(slot) in self.w.outdated

    def fleet_running(self) -> bool:
        return self.w.fleet_running

    def gwjoin(self, slot: int) -> dict[str, Any]:
        return dict(self.w.joins.get(int(slot)) or {})

    def gwjoin_card(self, slot: int) -> dict[str, Any]:
        return {}


class RtFacade:
    """Фасад таблицы транзита — то, что читает переключение: замок мира, маршрут — в журнал."""

    def __init__(self, w: World) -> None:
        self.w = w

    @property
    def switch_lock(self) -> Any:
        return self.w.switch_lock

    def switch_active(self, link_if: str) -> None:
        self.w.calls.append(("switch_active", link_if))


class RtSlots:
    """Слоты для маршрутизации — сами модули слотов стенда."""

    def __init__(self, st: Stand) -> None:
        self.st = st

    def gateways(self) -> list[Gw]:
        return self.st.ports.rows.gateways()  # type: ignore[return-value]

    def slot(self, slot: int | None) -> Any:
        return self.st.link.gw_slot(slot)

    def virtual(self, gw: Any) -> bool:
        return Link.virtual(gw)

    def replacing(self, slot: int | None) -> bool:
        return False


class RtReserve:
    def guest_spare(self) -> Any:
        return None

    def peer_slot(self) -> Any:
        return None


class RtHooks:
    """Шаги маршрутизации, которые читает переключение: ожидание замка — у мира стенда."""

    def __init__(self, st: Stand) -> None:
        self.st = st

    def switch_wait(self) -> float:
        return self.st.w.switch_wait

    def rt_slots(self) -> list[Any]:
        return self.st.rt.own_rt_slots()

    def link_ok(self) -> bool:
        return self.st.rt.routing_link_ok()


def routing_over(st: Stand) -> Routing:
    """Модуль маршрутизации над базой и миром стенда; недоступен — слот из `World.dead`."""
    ports = RoutingPorts(routing=RtFacade(st.w), settings=None, host=None, slots=RtSlots(st),  # type: ignore[arg-type]
                         reserve=RtReserve(), devices=None, identity=None, conf=None,  # type: ignore[arg-type]
                         denylist=None, active_hooks=RtHooks(st))  # type: ignore[arg-type]
    rt = Routing(st.kernel, clock=st.clock, ports=ports, events=st.events)
    rt._rt_unavailable = lambda slot: int(slot) in st.w.dead  # type: ignore[method-assign]
    return rt


class Hooks:
    """Шаги, подменяемые прежним слоем: здесь — сами модули (как переходник прежнего
    слоя), сверх того — файлы хоста стенда (ключ линка, тело link_next, токены)."""

    def __init__(self, st: Stand) -> None:
        self.st = st

    def __getattr__(self, name: str) -> Any:
        s = self.st
        table = {
            "run_link_script": s.link.run_link_script, "firewall_refresh": lambda: s.link.firewall_refresh(),
            "ensure_gateway_policy": s.mark.ensure_policy, "slot_env": s.link.slot_env, "lan_env": s.peers.lan_env,
            "rt_slots": s.rt.rt_slots, "active_gateway": lambda: s.rt.active_gateway(),
            "gateway_first_slot": s.link.first_slot, "gateway_next_slot": s.link.next_slot,
            "gateway_switch": s.rt.gateway_switch, "gw_slot": s.link.gw_slot, "gw_name": s.link.gw_name,
            "gw_display": s.link.gw_display, "gw_link": s.link.gw_link, "gw_ping_forget": s.link.ping_forget,
            "gw_display_h": s.link.gw_display_h,
            "gateway_ping": s.link.ping, "gateway_external_ip": s.link.external_ip,
            "gateway_ping_cached": s.link.ping_cached, "gateway_ping_failed_recently": s.link.ping_failed_recently,
            "gateway_states": s.link.gateway_states, "drift_pending": s.link.drift_pending,
            "drift_note": s.link.drift_note, "drift_text": s.link.drift_text,
            "drift_admin_lines": s.link.drift_admin_lines,
            "backup_event": s.rekey.backup_event, "gateway_rekey": s.rekey.state,
            "gateway_rekey_active": s.rekey.active, "gateway_rekey_abort": s.rekey.abort,
            "gateway_rekey_stage": lambda slot, *, auto: s.rekey.stage(slot, auto),
            "rekey_run": lambda gw, mode, i1=None: s.rekey.run(gw, mode, "" if i1 is None else i1),
            "gateway_i1_line": s.rekey.i1_line, "lan_off": s.lanmap.lan_off,
            "lan_space_problem": s.lanmap.space_problem, "lan_twins": s.lanmap.twins,
            "lan_space_card": s.lanmap.space_card, "lan_map_ensure": lambda: s.lanmap.ensure(),
            "gateway_resolver_addr": s.peers.resolver_addr, "gateway_peer_nets": s.peers.peer_nets,
            "gateway_transit_slots": s.peers.transit, "gw_bot_identity": s.token.identity,
        }
        return table[name]

    def switch_wait(self) -> float:
        return self.st.w.switch_wait

    def link_privkey(self, gw: Any) -> str:
        return f"DUMMY-PRIV-{getattr(gw, 'id', 0)}"

    def link_units_stale(self) -> bool:
        return False

    def slot_keys_forget(self, slot: int) -> None:
        self.st.w.calls.append(("slot_keys_forget", slot))

    def gateway_rekey_next_body(self, slot: int, *, stage: bool) -> dict[str, Any] | None:
        return {"id": "", "conf": "DUMMY", "fp": f"fp{slot}"}

    def gateway_link_i1(self, gw: Any) -> tuple[bool, str]:
        return True, ""

    def gw_bot_token(self, slot: int | None) -> str:
        return self.st.w.tokens.get(int(slot or 1), "")

    def gw_token_env_info(self, slot: int | None) -> tuple[str, str]:
        return ("GW_BOT_TOKEN" if int(slot or 1) == 1 else f"GW_BOT_TOKEN_{int(slot or 1)}", "/etc/awg-bot/env")

    def routing_error(self) -> tuple[type[Exception], ...]:
        return (HostError,)

    def set_gw_bot_token(self, token: str, slot: int | None) -> None:
        if ":" not in token:
            raise ServiceError("DUMMY")
        self.st.w.tokens[int(slot or 1)] = token.strip()

    def forget_gw_bot_token(self, slot: int | None) -> None:
        self.st.w.tokens.pop(int(slot or 1), None)


class Stand:
    def __init__(self, path: Path) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_state(self.kernel.conn())
            tables.ensure_services(self.kernel.conn())
        self.at = T0
        self.clock = Clock(now=lambda: self.at)
        self.events = Events(self.kernel, clock=self.clock)       # очередь событий стенда (строгая в тестах)
        self.w = World()
        self.ports = Ports(rows=Rows(self.w), host=Host(self.w), lan=_Lan(), setup=Setup(self.w),
                           nb=Neighbors(self.w), h=Hooks(self))  # type: ignore[arg-type]
        kw: dict[str, Any] = {"clock": self.clock, "ports": self.ports}
        self.link = Link(self.kernel, **kw, events=self.events)
        self.mark = Mark(self.kernel, **kw, events=self.events)
        self.rekey = Rekey(self.kernel, **kw, events=self.events)
        self.lanmap = LanMap(self.kernel, **kw)
        self.peers = Peers(self.kernel, **kw)
        self.token = Token(self.kernel, **kw)
        self.rt = routing_over(self)

    def tick(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)

    def slot(self, n: int, name: str = "NASPi", **kw: Any) -> Gw:
        """Слот на устройстве администратора."""
        dev = Dev(len(self.w.devs) + 10, ADMIN, name, public_key=f"DUMMY-PUB-{n}")
        self.w.devs[dev.id] = dev
        link_if, port, cidr = LINKS[n]
        gw = Gw(n, dev.id, link_if, port, cidr, preferred=0 if self.w.gws else 1, **kw)
        self.w.gws[n] = gw
        return gw

    def raw(self, key: str) -> str | None:
        return state.get(self.kernel.conn(), key)

    def close(self) -> None:
        self.kernel.close()
