"""Стенд модуля сопряжения шлюза агента: пустая база ядра с таблицами состояния,
часы под рукой теста, подставные соседи — строки слотов, устройства, скрипт
линка, набор обновлений, настройки.

Соседи ведут себя по своему договору ровно настолько, насколько их читает
модуль: строки слотов и устройства — словари стенда, скрипт линка помнит
режимы и отказывает по имени режима, токен — строка из номера слота и id,
смена ключей — запись, которую тест ставит сам. Шлюзовая сторона сессии —
настоящие эфемерные ключи (`agent/kernel/joinsas`).
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from awgbot.agent.kernel import joinsas, state, tables
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots.join.ops import Conf, Join, PolicyError, Ports

T0 = datetime(2026, 11, 12, 12, 0, 0, tzinfo=STORE_TZ)
ADMIN = 100                                              # профиль администратора
LINKS = {1: ("awglink", 443, "10.99.99.0/30"), 2: ("awglink2", 8443, "10.99.99.4/30"),
         3: ("awglink3", 9443, "10.99.99.8/30")}


@dataclass
class Gw:
    id: int
    device_id: int
    link_if: str
    link_port: int
    link_cidr: str


@dataclass
class Dev:
    id: int
    client_id: int
    name: str
    private_key: str | None = "DUMMY-KEY"
    routing_on: bool = False


@dataclass
class Made:
    device_id: int


@dataclass
class Release:
    tag: str


@dataclass
class Profile:
    id: int


@dataclass
class World:
    """Что видят соседи: строки слотов, устройства, вызовы по порядку."""
    gws: dict[int, Gw] = field(default_factory=dict)
    devs: dict[int, Dev] = field(default_factory=dict)
    admin: Profile | None = field(default_factory=lambda: Profile(ADMIN))
    calls: list[tuple[Any, ...]] = field(default_factory=list)
    fail: dict[str, str] = field(default_factory=dict)  # режим скрипта линка → его отказ
    rekeys: dict[int, dict[str, Any]] = field(default_factory=dict)
    fleet_running: bool = False
    fw_refuse: str = ""                                  # отказ строгой перерисовки файервола
    policy_refuse: str = ""                              # отказ обвязки маршрута
    peer: str = "203.0.113.50"
    tokens: dict[int, str] = field(default_factory=dict)
    stamped: set[str] = field(default_factory=set)
    next_dev: int = 500

    def calls_of(self, name: str) -> list[tuple[Any, ...]]:
        return [c for c in self.calls if c[0] == name]


class Devices:
    def __init__(self, w: World) -> None:
        self.w = w

    def get(self, device: int) -> Dev | None:
        return self.w.devs.get(int(device))

    def add(self, profile: int, name: str) -> Made:
        self.w.next_dev += 1
        self.w.devs[self.w.next_dev] = Dev(self.w.next_dev, profile, name)
        self.w.calls.append(("add_device", profile, name))
        return Made(self.w.next_dev)

    def remove(self, device: int) -> None:
        self.w.calls.append(("remove_device", device))
        self.w.devs.pop(int(device), None)


class Identity:
    def __init__(self, w: World) -> None:
        self.w = w

    def admin(self) -> Profile | None:
        return self.w.admin


class Host:
    def __init__(self, w: World) -> None:
        self.w = w

    def link_script(self, mode: str, env: dict[str, Any]) -> None:
        self.w.calls.append(("link", mode, dict(env)))
        if mode in self.w.fail:
            raise ServiceError(self.w.fail[mode])
        if mode == "--join-stage":
            self.w.stamped.add(str(env["LINK_IF"]))
        elif mode in ("--join-revert", "--join-drop", "--rollback", "--rekey"):
            self.w.stamped.discard(str(env["LINK_IF"]))

    def drop_policy(self, slot: int, link_if: str) -> None:
        self.w.calls.append(("drop_policy", slot, link_if))
        if self.w.policy_refuse:
            raise PolicyError(self.w.policy_refuse)

    def invalidate_self_check(self) -> None:
        self.w.calls.append(("self_check",))

    def peer_endpoint(self, link_if: str) -> str | None:
        return self.w.peer

    def token(self, slot: Any, join_id: str, *, version: str = "", expires: str = "") -> str:
        return f"AWGJ1.DUMMY-{int(slot.id)}-{join_id}"

    def stamped(self, link_if: str) -> bool:
        return link_if in self.w.stamped


class Slots:
    def __init__(self, w: World) -> None:
        self.w = w

    def gateway(self, slot: int) -> Gw | None:
        return self.w.gws.get(int(slot))

    def gateways(self) -> list[Gw]:
        return list(self.w.gws.values())

    def by_device(self, device: int) -> Gw | None:
        return next((g for g in self.w.gws.values() if g.device_id == int(device)), None)

    def update(self, slot: int, *, device_id: int) -> None:
        self.w.gws[int(slot)].device_id = int(device_id)

    def delete(self, slot: int) -> None:
        self.w.calls.append(("gateway_delete", slot))
        self.w.gws.pop(int(slot), None)

    def env(self, slot: Any) -> dict[str, Any]:
        return {"LINK_IF": slot.link_if, "LINK_PORT": str(slot.link_port), "LINK_CIDR": slot.link_cidr}

    def rekey(self, slot: int) -> dict[str, Any]:
        return dict(self.w.rekeys.get(int(slot)) or {})

    def rekey_abort(self, slot: Any) -> None:
        self.w.calls.append(("rekey_abort", int(slot.id)))
        self.w.rekeys.pop(int(slot.id), None)

    def rekey_stage(self, slot: int, *, auto: str) -> None:
        self.w.calls.append(("rekey_stage", slot, auto))
        self.w.rekeys[int(slot)] = {"auto": auto, "state": "staged"}

    def rekey_next_body(self, slot: int) -> dict[str, Any] | None:
        rk = self.w.rekeys.get(int(slot))
        return {"id": "r1", "conf": "[Interface]\nPrivateKey = DUMMY\n"} if rk else None

    def link_forget(self, slot: int) -> None:
        self.w.calls.append(("link_forget", slot))

    def snapshot(self, slot: int) -> dict[str, Any] | None:
        return {"agent_version": "v4.9.0"}

    def firewall_refresh(self, strict: bool = False) -> None:
        self.w.calls.append(("firewall", strict))
        if strict and self.w.fw_refuse:
            raise ServiceError(self.w.fw_refuse)

    def ensure_policy(self) -> None:
        self.w.calls.append(("ensure_policy",))

    def channel_touch(self) -> None:
        self.w.calls.append(("channel_touch",))

    def name(self, gw: Gw) -> str:
        return f"slot-{gw.id}"

    def slot_add(self, device: int, link_if: str, port: int, cidr: str, *, slot: int) -> None:
        self.w.calls.append(("slot_add", device, slot))
        self.w.gws[int(slot)] = Gw(int(slot), int(device), link_if, int(port), cidr)

    def device_replace(self, slot: int, device: int) -> None:
        self.w.calls.append(("device_replace", slot, device))
        self.w.gws[int(slot)].device_id = int(device)

    def set_routing_device(self, device: int, on: bool) -> None:
        self.w.calls.append(("routing_device", device, on))

    def slot_forget(self, slot: int) -> None:
        self.w.calls.append(("slot_forget", slot))

    def bot_token(self, slot: int) -> str | None:
        return self.w.tokens.get(int(slot))

    def bot_identity(self, slot: int) -> dict[str, Any] | None:
        return {"username": "DUMMY_gw_bot"}

    def token_mark(self, slot: int, token: str) -> None:
        self.w.calls.append(("token_mark", slot, token))

    def bot_choice(self, slot: int, off: bool) -> None:
        self.w.calls.append(("bot_choice", slot, off))


class Fleet:
    def __init__(self, w: World) -> None:
        self.w = w

    def running(self) -> bool:
        return self.w.fleet_running

    def gw_target(self) -> Release | None:
        return Release("v4.9.0")

    def releases(self) -> list[object] | None:
        return [object()]

    def server_release_build(self) -> bool:
        return True


class GwSide:
    """Шлюзовая сторона сессии: эфемерная пара, код и ключ сопряжения — как у агента шлюза."""

    def __init__(self, join_id: str, slot: int) -> None:
        self.join_id, self.slot = join_id, slot
        self.priv, self.pub = joinsas.new_pair()
        self.code = ""
        self.kp = b""

    def hello(self, host: str = "gw-host") -> dict[str, Any]:
        return {"join": self.join_id, "host": host, "caps": ["id1"],
                "eph": base64.urlsafe_b64encode(self.pub).decode().rstrip("=")}

    def eph_in(self, body: dict[str, Any]) -> str:
        s_pub = base64.urlsafe_b64decode(str(body["eph"]) + "==")
        k = joinsas.shared(self.priv, s_pub)
        self.code = joinsas.code(self.join_id, self.slot, self.pub, s_pub, k)
        self.kp = joinsas.pair_key(self.join_id, k)
        return self.code


class Stand:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_state(self.kernel.conn())
            tables.ensure_services(self.kernel.conn())
        self.at = T0
        self.clock = Clock(now=lambda: self.at)
        self.w = World()
        self.conf = Conf(gateways_max=3, link_ports=[p for _i, p, _c in LINKS.values()],
                         link_cidrs=[c for _i, _p, c in LINKS.values()], gw_interface="awglink", lan_slots=15,
                         updates_repo="", installed_version="4.9.0", admin_id=12345, server_bot="DUMMY_bot",
                         guest=False)
        self.ports = Ports(devices=Devices(self.w), identity=Identity(self.w), host=Host(self.w), slots=Slots(self.w),
                           fleet=Fleet(self.w), conf=lambda: self.conf)
        self.join = Join(self.kernel, clock=self.clock, ports=self.ports)

    def tick(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)

    def admin_device(self, name: str = "NASPi", **kw: Any) -> Dev:
        dev = Dev(len(self.w.devs) + 10, ADMIN, name, **kw)
        self.w.devs[dev.id] = dev
        return dev

    def slot(self, n: int, name: str = "NASPi") -> Gw:
        """Слот на постоянных ключах с устройством администратора."""
        link_if, port, cidr = LINKS[n]
        gw = Gw(n, self.admin_device(name).id, link_if, port, cidr)
        self.w.gws[n] = gw
        return gw

    def connect(self, slot: int) -> tuple[GwSide, dict[str, Any]]:
        side = GwSide(self.join.get(slot)["id"], slot)
        res = self.join.hello(slot, side.hello())
        assert res["ok"], res
        side.eph_in(res["body"])
        return side, res

    def raw(self, slot: int) -> str | None:
        return state.get(self.kernel.conn(), f"gw_join_{slot}")

    def close(self) -> None:
        self.kernel.close()
