"""Подъём РФ-доступа через второй сервер (`reserve/rfpeer`) для тестов.

Договор (`rfpeer/api.py`): сборка `RfPeer(state, settings, events, session, pair, routing, peers, slots, transit)` —
`build.build(...)` подпакета. Сюда собрано то, чего договор не называет, а тестам нужно (на стыке правится одно место):

- имя функции сборки — `build` в `rfpeer/build.py`; аргументы — именами докстроки;
- `state` — `kernel.state.State` таблицы `st_reserve` (владелец `reserve`, строгий режим);
- `settings` — `kernel.conf.Conf` (здесь `DictConf`) над объявлениями `reserve` и `routing`;
- `events` — очередь событий модуля `reserve` (`EventLog` обвязки, сверка с каталогом);
- `routing`, `peers`, `slots` — договоры соседей целиком (`fake(Api)`); `session`, `pair`, `transit` — узкие протоколы
  `rfpeer/api.py`;
- часы: моменты `since` и сроки (`ALIVE_CACHE_S`, редкий замер) договор сборке не называет. Если подпись `build` знает
  `clock` (`kernel.clock.Clock`), `monotonic` (монотонные часы) или `kernel`, они передаются — подставные часы теста;
  иначе тело берёт свои, и проверки моментов сверяют их только между собой, не с часами теста;
- «линк пары жив» — `peers.link_live(link).handshake` свежий (момент подставных часов); мёртв — рукопожатия нет;
- `transit.read()` — `(байт к линкам слотов, байт обратно, поколение таблицы)`: какое из двух чисел — `up`, какое —
  `down`, договор не говорит; тесты сверяют пару без порядка.
"""
from __future__ import annotations

import inspect
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import LinkLive
from awgbot.agent.reserve.model import SETTINGS as RESERVE_SETTINGS
from awgbot.agent.reserve.rfpeer import api as rfpeer_api
from awgbot.agent.reserve.rfpeer.model import RF_PEER_ID
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import SETTINGS as ROUTING_SETTINGS
from awgbot.agent.routing.model import Active, Engine, SlotHealth
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.agent.wire.pair.st import St, StPkg, StRfp
from tests5.kit import T0, DictConf, EventLog, FakeClock, fake, kernel_db

DECLARED = tuple(d for d in RESERVE_SETTINGS + ROUTING_SETTINGS if not d.secret)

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
    link_alive: list[bool] = field(default_factory=lambda: [True])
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
    from awgbot.agent.reserve.rfpeer import build   # лениво: тела может ещё не быть
    fn = build.build
    args: dict[str, Any] = dict(state=rig.state, settings=rig.conf, events=rig.events, session=rig.session,
                                pair=rig.pair, routing=rig.routing, peers=rig.peers, slots=rig.slots,
                                transit=rig.transit)
    extras: dict[str, Any] = dict(clock=rig.clock.clock, monotonic=rig.clock.monotonic, kernel=rig.kernel)
    params = inspect.signature(fn).parameters
    args.update({k: v for k, v in extras.items() if k in params})
    return fn(**args)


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
    peers = fake(peers_api.Api)
    peers.answer("link_allowed_put", None)
    slots = fake(slots_api.Api)
    slots.answer("list", [own_slot(1)])
    transit = fake(rfpeer_api.Transit)
    transit.answer("read", (0, 0, "g1"))
    rig = Rig(tmp_path=tmp_path, kernel=kernel, clock=clock, conf=conf, events=events, state=state, session=session,
              pair=pair, routing=routing, peers=peers, slots=slots, transit=transit)
    peers.answer_with("link_live", lambda iface: LinkLive(
        handshake=clock.moment() if rig.link_alive[0] else None, rx=1000, tx=1000,   # type: ignore[arg-type]
        endpoint="198.51.100.6:47101" if rig.link_alive[0] else None))
    rig.rf = build_rf(rig)
    return rig


__all__ = ["DECLARED", "ENGINE_OFF", "ENGINE_ON", "LINK", "NARROW", "PEER", "PEER4", "Rig", "SELF4", "ZONE_RF",
           "active", "build_rf", "health", "make", "own_slot", "peer_st"]
