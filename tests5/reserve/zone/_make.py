"""Подъём гостевой зоны (`reserve/zone`) для тестов: подставная сторона хоста, соседи, настройки, база.

Сборка — по договору (`zone/api.py`, раздел «Сборка»): `build.build(host, settings, telegram, configs, peers_st, *,
state, events, peers, routing, channel, released, health, firewall, keypair, rand)` и `build.guest_spare(hosted,
routing, idle, *, monotonic, rnd)`. Соседи — `fake` их договоров (`telegram.Api`, `configs.Api`, `peers.Ifaces`,
`health.Api`, `firewall.Api`, `routing.Api`) либо узких протоколов подпакета (`needs.Routing`, `needs.Channel`,
`_verdict.IdleProbe`); `host` — `fake(ZoneHost)`; `settings` — `DictConf` над объявлениями `reserve`; `released` —
вызываемое, отдающее `Rig.replica[0]`; `rand` — по умолчанию настоящий, тест порта подставляет свой.

Догадка стенда, которой договор не называет: имя интерфейса стороны линка слота — слот 1 `awglink`, слот N
`awglinkN` (договор службы хоста `zone.iface_show`: «`awglink`, `awglink2`…»).
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import Networks
from awgbot.agent.configs import api as configs_api
from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.health import api as health_api
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.host import HostRefusal, HostRefused
from awgbot.agent.kernel.state import State
from awgbot.agent.peers import api as peers_api
from awgbot.agent.reserve._verdict import IdleProbe
from awgbot.agent.reserve.model import SETTINGS as RESERVE_SETTINGS
from awgbot.agent.reserve.zone import needs
from awgbot.agent.reserve.zone.api import ZoneHost
from awgbot.agent.routing.model import Monitor
from awgbot.agent.wire.pair.st import St, StPkg, StRfp
from awgbot.agent.wire.pair.words import ZoneAsk
from awgbot.core.zone.model import GuestSizes, Plan, ZoneLive, ZoneState
from tests5.kit import DictConf, EventLog, FakeClock, fake, kernel_db

DECLARED = tuple(d for d in RESERVE_SETTINGS if not d.secret)

# данные-заглушки: адреса — документационные сети
RSV_CIDRS = ("198.51.100.0/30", "198.51.100.4/30", "198.51.100.8/30", "198.51.100.12/30")
OWN_HOST = "203.0.113.10"
KEEPALIVE = "25"
CHANNEL_PORT = 8787
RF_TABLE = 100
TG = Networks(core=("203.0.113.0/26",), learned=("203.0.113.64/26",), out=("203.0.113.128/26",))
REPLICA = b"DUMMY-snapshot"

SETTINGS: dict[str, object] = {
    "reserve.rsv_cidrs": RSV_CIDRS,
}

PLAN_OK = Plan(store="tmpfs-noswap", cake=False, netns=True, awg=True, webhook_port=443, zone=False,   # type: ignore[arg-type]
               dnsmasq=True, conntrack=True, python=True)
LIVE_NONE = ZoneLive(zone=False, tg=False, store=False, guest=False, rep=False)
STATE_NONE = ZoneState(phase="", zone=False, iface=None, ifaces=(), ports=(), zone_cidr=None, zone_rf_cidr=None,
                       zone_tg_cidr=None, tg=False, netmap=(), netmap_why="", netmap_miss=(), admin=(),
                       probe_addr=None, probe_net=None, probe_port=None, cake="", webhook_port=None, relay_to=None,
                       taken_at=None, serving_at=None, relay_at=None, wiped_at=None)
SIZES_NONE = GuestSizes(db=0, rep=0, rep_db=0)                            # type: ignore[arg-type]
MIB = 1 << 20


def side_iface(slot: int) -> str:
    """Догадка: имя интерфейса стороны линка слота в зоне."""
    return "awglink" if slot == 1 else f"awglink{slot}"


def refusal(op: str, code: str = "failed", why: str = "", detail: str = "") -> HostRefused:
    """Отказ службы хоста так, как его поднимает сторона хоста подпакета."""
    return HostRefused(HostRefusal(op=f"zone.{op}", code=code, why=why, detail=detail))   # type: ignore[arg-type]


def gw_key() -> str:
    """Открытый ключ шлюза по форме (собран в коде, не настоящий)."""
    from awgbot.agent.kernel import wgkeys
    return str(wgkeys.keypair()[1])


def gw_psk() -> str:
    from awgbot.agent.kernel import wgkeys
    return str(wgkeys.psk())


def pub_of(priv: str) -> str:
    """Открытый ключ из закрытого (та же математика, что у WireGuard)."""
    from nacl.public import PrivateKey
    return base64.b64encode(bytes(PrivateKey(base64.b64decode(priv)).public_key)).decode()


def ask(slot: int, pub: str | None = None, psk: str | None = None) -> ZoneAsk:
    return ZoneAsk(slot=slot, pub=gw_key() if pub is None else pub, psk=gw_psk() if psk is None else psk)


def peer_st(ports: tuple[int, ...] = (51820,), rfp: StRfp | None = None) -> St:
    """Последнее `st` второй стороны (её порты AWG займут клоны у хоста)."""
    return St(ready=True, name="Beta", version="4.9.0", gen=2, ports=ports, host="beta.example.org", you="",
              admin=(), admin_opened=False, gw=True, tg_path=False, out="home", inn="idle", ep="",
              pkg=StPkg(gen=0, fp=""), healthy=True, can_return=True, online=0, mem_free=0, rfp=rfp)


def zone_state(**over: Any) -> ZoneState:
    return replace(STATE_NONE, **over)


@dataclass
class Rig:
    """Зона над подставными соседями. `set(op, v)` / `fail(op, e)` — сменить исход стороны хоста."""
    tmp_path: Path
    kernel: Kernel
    clock: FakeClock
    conf: DictConf
    events: EventLog
    state: State
    host: Any
    telegram: Any
    configs: Any
    health: Any
    peers: Any
    routing: Any
    channel: Any
    firewall: Any
    peer: list[St | None] = field(default_factory=lambda: [peer_st()])
    replica: list[bytes | None] = field(default_factory=lambda: [REPLICA])
    rand: Any = None
    zone: Any = None

    # ── сценарий стороны хоста ───────────────────────────────────────────────
    def set(self, op: str, value: Any = None) -> "Rig":
        self.host.reset(op).answer(op, value)
        return self

    def set_with(self, op: str, fn: Callable[..., Any]) -> "Rig":
        self.host.reset(op).answer_with(op, fn)
        return self

    def fail(self, op: str, error: BaseException) -> "Rig":
        self.host.reset(op).raises(op, error)
        return self

    def calls(self, op: str) -> list[Any]:
        return list(self.host.calls_of(op))

    def peers_st(self) -> St | None:
        return self.peer[0]

    def released(self) -> bytes | None:
        return self.replica[0]

    def rebuild(self) -> Any:
        """Процесс перезапущен: новая зона над той же базой и теми же соседями."""
        self.zone = build_zone(self)
        return self.zone


def build_zone(rig: Rig) -> Any:
    from awgbot.agent.reserve.zone import build
    extra: dict[str, Any] = {} if rig.rand is None else {"rand": rig.rand}
    return build.build(rig.host, rig.conf, rig.telegram, rig.configs, rig.peers_st, state=rig.state,
                       events=rig.events, peers=rig.peers, routing=rig.routing, channel=rig.channel,
                       released=rig.released, health=rig.health, firewall=rig.firewall, **extra)


def guest_spare(hosted: Callable[[], Any], routing: Any, idle: Any, clock: FakeClock,
                rnd: Callable[[], float] | None = None) -> Any:
    from awgbot.agent.reserve.zone import build
    extra: dict[str, Any] = {} if rnd is None else {"rnd": rnd}
    return build.guest_spare(hosted, routing, idle, monotonic=clock.monotonic, **extra)


def idle_probe(seconds: int = 300) -> Any:
    """Срок замера несущего трафик запасного (`_verdict.IdleProbe`: поле `idle_probe` чисел автомата)."""
    idle = fake(IdleProbe)
    idle.answer("monitor", Monitor(probe=30, window=10, need=3, auto=True, min_interval=600,   # type: ignore[arg-type]
                                   standby_probe=300, idle_probe=seconds))                    # type: ignore[arg-type]
    return idle


def make(tmp_path: Path, settings: dict[str, object] | None = None, *, defaults: bool = True) -> Rig:
    kernel = kernel_db(tmp_path / "zone.db")
    clock = FakeClock()
    conf = DictConf(DECLARED, {**SETTINGS, **(settings or {})})
    events = EventLog("reserve", kernel=kernel)
    state = State(kernel, "st_reserve", owner="reserve", strict=True, clock=clock.clock)
    host = fake(ZoneHost)
    telegram = fake(telegram_api.Api)
    telegram.answer("networks", TG)
    configs = fake(configs_api.Api)
    configs.answer("own_host", OWN_HOST)
    configs.answer("keepalive", KEEPALIVE)
    health = fake(health_api.Api)
    health.answer("memory", 8 * 1024 * MIB)
    peers = fake(peers_api.Ifaces)
    peers.answer("heads", [])
    peers.answer("ifaces", [])
    routing = fake(needs.Routing)
    routing.answer("table", RF_TABLE)
    channel = fake(needs.Channel)
    channel.answer("channel_port", CHANNEL_PORT)
    firewall = fake(firewall_api.Api)
    firewall.answer("sync", "ok")
    if defaults:
        # чтения, которые тело вправе делать по ходу любой операции; действия задаёт сам тест
        host.answer("plan", PLAN_OK)
        host.answer("state", STATE_NONE)
        host.answer("live", LIVE_NONE)
        host.answer("guest_sizes", SIZES_NONE)
        host.answer("guest_active", False)
    rig = Rig(tmp_path=tmp_path, kernel=kernel, clock=clock, conf=conf, events=events, state=state, host=host,
              telegram=telegram, configs=configs, health=health, peers=peers, routing=routing, channel=channel,
              firewall=firewall)
    rig.zone = build_zone(rig)
    return rig


__all__ = ["CHANNEL_PORT", "DECLARED", "KEEPALIVE", "LIVE_NONE", "MIB", "OWN_HOST", "PLAN_OK", "REPLICA", "RF_TABLE",
           "RSV_CIDRS", "Rig", "SETTINGS", "SIZES_NONE", "STATE_NONE", "TG", "ask", "build_zone", "guest_spare",
           "gw_key", "gw_psk", "idle_probe", "make", "peer_st", "pub_of", "refusal", "side_iface", "zone_state"]
