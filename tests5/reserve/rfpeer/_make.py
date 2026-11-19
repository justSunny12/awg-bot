"""Подъём РФ-доступа через второй сервер (`reserve/rfpeer`) для тестов.

Сборка — по договору (`rfpeer/api.py`, раздел «Сборка»): `build.build(state, settings, events, session, pair,
routing, peers, slots, transit, idle, *, clock, monotonic, firewall, rnd)`. `state` — `kernel.state.State` таблицы
`st_reserve` (владелец `reserve`, строгий режим); `settings` — `DictConf` над объявлениями `reserve`; `events` —
`EventLog` обвязки (сверка с каталогом); `routing`, `peers`, `slots`, `firewall` — `fake` договоров соседей целиком;
`session`, `pair`, `transit` — узкие протоколы `rfpeer/api.py`, `idle` — `_verdict.IdleProbe`; часы — подставные.
«Линк пары жив» — `peers.link_live(link).handshake` свежий по подставным часам; мёртв — рукопожатия нет.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import LinkLive
from awgbot.agent.reserve._verdict import IdleProbe
from awgbot.agent.reserve.model import SETTINGS as RESERVE_SETTINGS
from awgbot.agent.reserve.rfpeer import api as rfpeer_api
from awgbot.agent.reserve.rfpeer.model import RF_PEER_ID
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Active, Engine, Monitor, SlotHealth
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.agent.wire.pair.st import St, StPkg, StRfp
from tests5.kit import T0, DictConf, EventLog, FakeClock, fake, kernel_db

DECLARED = tuple(d for d in RESERVE_SETTINGS if not d.secret)
IDLE_S = 300                                     # срок замера несущего трафик слота (`IdleProbe`)
MIN_INTERVAL_S = 600                             # наименьший интервал переключений (`routing.monitor()`)
STANDBY_S = 300                                  # срок замера ждущего запасного (`routing.monitor()`)
MONITOR = Monitor(probe=30, window=10, need=3, auto=True, min_interval=MIN_INTERVAL_S,     # type: ignore[arg-type]
                  standby_probe=STANDBY_S, idle_probe=IDLE_S)                               # type: ignore[arg-type]

# данные-заглушки: адреса — документационные сети
PEER = "Beta"
LINK = "awgp0"
PEER4 = "198.51.100.6"
SELF4 = "198.51.100.5"
NARROW = [f"{PEER4}/32"]
ZONE_RF = "169.254.77.4/30"

ENGINE_ON = Engine(provisioned=True, awake=True, enabled=True, working=True, why=None, layer=None, net=None,
                   passing=True)
ENGINE_OFF = replace(ENGINE_ON, enabled=False, working=False, why="disabled", passing=False)


def own_slot(slot: int = 1, usable: bool = True) -> Slot:
    return Slot(id=slot, device=slot, name=f"GW{slot}", label="", link="awglink" if slot == 1 else f"awglink{slot}",
                preferred=slot == 1, lan_mode=False, lan_subnets=[], replacing=False, usable=usable,
                created_at=T0.isoformat(timespec="seconds"))                # type: ignore[arg-type]


def health(slot: int = 1, alive: bool = True, spare: bool = False) -> SlotHealth:
    return SlotHealth(slot=slot, spare=spare, standing="alive" if alive else "dead",
                      verdict="ok" if alive else "down", bad_for=0 if alive else 600,      # type: ignore[arg-type]
                      down_since=None if alive else T0.isoformat(timespec="seconds"),       # type: ignore[arg-type]
                      up_streak=5 if alive else 0, stable=alive)


def active(slot: int | None = 1, spare: bool = False) -> Active:
    return Active(slot=slot, spare=spare, switched_at=None, hold=None)


def peer_st(rfp: StRfp | None) -> St:
    return St(ready=True, name=PEER, version="4.9.0", gen=2, ports=(51820,), host="beta.example.org", you="",
              admin=(), admin_opened=False, gw=True, tg_path=False, out="home", inn="idle", ep="",
              pkg=StPkg(gen=0, fp=""), healthy=True, can_return=True, online=0, mem_free=0, rfp=rfp)


@dataclass
class Rig:
    tmp_path: Path
    kernel: Kernel
    clock: FakeClock
    conf: DictConf
    events: EventLog
    state: State
    session: Any
    pair: Any
    routing: Any
    peers: Any
    slots: Any
    transit: Any
    idle: Any
    firewall: Any
    link_alive: list[bool] = field(default_factory=lambda: [True])
    link_rx: list[int] = field(default_factory=lambda: [1000])
    rnd: Any = None
    rf: Any = None

    # ── сценарий соседей ─────────────────────────────────────────────────────
    def set(self, who: Any, op: str, value: Any) -> "Rig":
        who.reset(op).answer(op, value)
        return self

    def peer_says(self, offer: bool = True, why: str | None = None, use: str = "") -> "Rig":
        """Последнее `st` второй стороны с частью `rfp`."""
        return self.set(self.session, "peer_st", peer_st(StRfp(offer=offer, why=why, use=use)))   # type: ignore[arg-type]

    def peer_silent(self) -> "Rig":
        """Вторая сторона ещё не сказала `rfp` (последнее `st` без части)."""
        return self.set(self.session, "peer_st", peer_st(None))

    def unpaired(self) -> "Rig":
        self.set(self.pair, "peer_name", "")
        self.set(self.pair, "link", None)
        self.set(self.pair, "peer4", None)
        return self.set(self.pair, "self4", None)

    def own(self, *healths: SlotHealth, act: Active | None = None) -> "Rig":
        self.set(self.routing, "slots", list(healths))
        if act is not None:
            self.set(self.routing, "active", act)
        return self

    def on_peer_slot(self) -> "Rig":
        """Трафик несёт слот «шлюзы второго сервера»."""
        return self.set(self.routing, "active", active(RF_PEER_ID, spare=True))

    def tick(self, n: int = 1) -> None:
        for _ in range(n):
            self.rf.tick()

    def emitted(self, kind: str) -> list[Any]:
        return self.events.of(kind)

    def st_said(self) -> int:
        return len(self.session.calls_of("st_changed"))

    def rebuild(self) -> Any:
        """Процесс перезапущен: новый подпакет над той же базой и теми же соседями."""
        self.rf = build_rf(self)
        return self.rf


def build_rf(rig: Rig) -> Any:
    from awgbot.agent.reserve.rfpeer import build
    extra: dict[str, Any] = {} if rig.rnd is None else {"rnd": rig.rnd}
    return build.build(rig.state, rig.conf, rig.events, rig.session, rig.pair, rig.routing, rig.peers, rig.slots,
                       rig.transit, rig.idle, clock=rig.clock.clock, monotonic=rig.clock.monotonic,
                       firewall=rig.firewall, **extra)


def make(tmp_path: Path, settings: dict[str, object] | None = None) -> Rig:
    kernel = kernel_db(tmp_path / "rfpeer.db")
    clock = FakeClock()
    conf = DictConf(DECLARED, {"reserve.zone_rf_cidr": ZONE_RF, **(settings or {})})
    events = EventLog("reserve", kernel=kernel)
    state = State(kernel, "st_reserve", owner="reserve", strict=True, clock=clock.clock)
    session = fake(rfpeer_api.Session)
    session.answer("peer_st", peer_st(StRfp(offer=True, why=None, use="")))
    session.answer("st_changed", None)
    pair = fake(rfpeer_api.Pair)
    pair.answer("peer_name", PEER)
    pair.answer("link", LINK)
    pair.answer("peer4", PEER4)
    pair.answer("self4", SELF4)
    routing = fake(routing_api.Api)
    routing.answer("active", active(1))
    routing.answer("slots", [health(1)])
    routing.answer("engine", ENGINE_ON)
    routing.answer("release", None)
    routing.answer("probe_via", "ok")
    routing.answer("monitor", MONITOR)
    peers = fake(peers_api.Api)
    peers.answer("link_allowed_put", None)
    slots = fake(slots_api.Api)
    slots.answer("list", [own_slot(1)])
    transit = fake(rfpeer_api.Transit)
    transit.answer("rf_transit", (0, 0, "g1"))
    idle = fake(IdleProbe)
    idle.answer("monitor", MONITOR)
    firewall = fake(firewall_api.Api)
    firewall.answer("sync", "ok")
    rig = Rig(tmp_path=tmp_path, kernel=kernel, clock=clock, conf=conf, events=events, state=state, session=session,
              pair=pair, routing=routing, peers=peers, slots=slots, transit=transit, idle=idle, firewall=firewall)
    peers.answer_with("link_live", lambda iface: LinkLive(
        handshake=clock.moment() if rig.link_alive[0] else None, rx=rig.link_rx[0], tx=1000,   # type: ignore[arg-type]
        endpoint="198.51.100.6:47101" if rig.link_alive[0] else None))
    rig.rf = build_rf(rig)
    return rig


__all__ = ["DECLARED", "ENGINE_OFF", "ENGINE_ON", "IDLE_S", "LINK", "MIN_INTERVAL_S", "MONITOR", "NARROW", "PEER",
           "PEER4", "Rig", "SELF4", "STANDBY_S", "ZONE_RF", "active", "build_rf", "health", "make", "own_slot",
           "peer_st"]
