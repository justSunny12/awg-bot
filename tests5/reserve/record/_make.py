"""Подъём DNS-записи имени пользователей (`reserve/record`) для тестов.

Сборка — по разделу «Сборка» договора (`record/api.py`): `build(engine, state, configs, session, slots, names, http,
resolve, *, kernel, pair, clock, monotonic)` и `bind(engine, record)` (её зовёт тот, кто регистрирует автомат
`record`, — здесь стенд). Сверх договора стенд решает только то, что дело теста:

- `engine` — настоящий движок `fsm.machines.Machines` над временной базой с таблицами каркаса; часы движка — часы
  теста, монотонные — `FakeClock.monotonic`, загрузка хоста — одна; действия исполняются в такте движка
  (`engine.tick()`), без пула;
- соседи-автоматы, чьи проекции может читать тело или таблица `record` (`OutView`, `BackView`, `InView`, `RightView`,
  `LeadView`, `JrnView`), — игрушечные автоматы стенда, проекции которых собираются из флагов стенда (`rig.fenced`,
  `rig.following`);
- автомат `record` подпакет не регистрирует — стенд ставит игрушечный (состояния и события — из `table_model`, данные
  строки — `RecordData`): смена провайдера и токена из покоя — принять, на шаге записи (`*/set`) — отказ
  `RecordRefused("busy")` изнутри перехода; `out:point` — войти в шаг записи и поставить `Call(DnsPut)`;
  `tick:record_watch` «пора» — поставить `Call(OwnIp)` и `Call(DnsProbe)`; исходы `effect:own_ip` и
  `effect:dns_probe` — положить в строку `own` и `probed`; `button:record_return`, `effect:dns_put` — принять. Тела
  событий игрушечный автомат копит в `rig.toy_log` (после фиксации);
- `state` — `kernel.state.State` таблицы `st_reserve` (владелец `reserve`, строгий режим);
- `configs` — `fake(configs.api.Api)`: `server_host` — из `rig.host` (имя записи), `own_host` — из `rig.self_host`,
  пусто — тот же `rig.host` (собственный адрес сервера, как у настройки без `self_host`); `session` —
  `fake(session.api.Session)`: `peer_st` — из `rig.peer` (`None` — не говорила); `slots` — `fake(slots.api.Api)`:
  `list` и `channel(slot).srv_ep` — из `rig.gateways`; `pair` — `fake(PairStore)`: `peer` — из `rig.pair_peer`;
- `names` — настоящий `common.dnsauth.Names` над подставной сетью DNS (`DnsNet`) и монотонными часами теста;
- `http` — `FakeHttp` по протоколу `Http`: маршруты (метод, подстрока адреса) → (код, тело) или исключение; каждый
  запрос записывается; «стоимость» запроса — сдвиг часов теста (для проверки срока вызова);
- `resolve` — `fake_call(Resolve)` над словарём `rig.system` (имя → адреса);
- откат транзакции перехода (проверка «одной фиксацией») стенд делает временным триггером на `rsv_trace`: движок
  пишет строку журнала переходов в транзакции перехода последней, отказ её вставки откатывает весь переход.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, get_args

from awgbot.agent.configs import api as configs_api
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.fsm import store as fsm_store
from awgbot.agent.reserve.fsm.machines import Machines
from awgbot.agent.reserve.fsm.table import Call, Event, MachineSpec, Next, Row, Transition
from awgbot.agent.reserve.fsm.views import (BackView, Fenced, InView, JrnView, LeadView, OutView, RecordEvent,
                                            RecordView, RightView)
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.pair.store.model import Peer
from awgbot.agent.reserve.record import api as record_api
from awgbot.agent.reserve.record.model import (EV_OWN_IP, EV_PROBE, DnsProbe, DnsProbed, DnsPut, OwnIp, OwnIpGot,
                                               RecordRefused)
from awgbot.agent.reserve.record.table_model import (RECORD_STATES, OwnSeen, Point, RecordData, RecordTableEvent,
                                                     WatchTick)
from awgbot.agent.reserve.session import api as session_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Channel, Slot
from awgbot.agent.wire.pair.st import St, StPkg
from awgbot.common import dnsauth
from tests5.kit import T0, FakeClock, fake, kernel_db
from tests5.kit.neighbour import fake_call
from tests5.reserve.fsm._make import Data, Events, initial
# заглушки, сеть DNS и шов HTTP — в `_net.py`; тесты берут их отсюда же
from tests5.reserve.record._net import (DEEP, DP_A, DP_NAME, DUCK_NAME, DYN_PASS, DYN_SERVER, DYN_URL,  # noqa: F401
                                        DYN_USER, FOREIGN, NAME, NEW, NS_ADDR, OWN, PEER, PEER_HOST, TOKEN, DnsNet,
                                        FakeHttp, HttpCall, cf_error, cf_routes, dp_error, dp_records, dp_routes,
                                        silent)


# ── соседи ───────────────────────────────────────────────────────────────────
def peer_st(host: str = PEER, you: str = "") -> St:
    return St(ready=True, name="Beta", version="4.9.0", gen=2, ports=(51820,), host=host, you=you, admin=(),
              admin_opened=False, gw=False, tg_path=False, out="home", inn="idle", ep="", pkg=StPkg(gen=0, fp=""),
              healthy=True, can_return=True, online=0, mem_free=0)          # type: ignore[arg-type]


def own_slot(n: int) -> Slot:
    return Slot(id=n, device=100 + n, name=f"Gw{n}", label="", link=f"awglink{n}", preferred=n == 1,  # type: ignore[arg-type]
                lan_mode=False, lan_subnets=[], replacing=False, usable=True,
                created_at=T0.isoformat(timespec="seconds"))                # type: ignore[arg-type]


def channel(n: int, srv_ep: str | None) -> Channel:
    return Channel(slot=n, online=True, link_fresh=True, since=None, seen_at=None, ever=True,  # type: ignore[arg-type]
                   has_snap=True, snapshot_at=None, version="4.9.0", awg_generation=2, outdated=False,  # type: ignore[arg-type]
                   other=None, clock_skew=None, egress_ok=None, lan_addr=None, bot=None, no_bot=True,
                   bot_removable=False, attn=None, srv_ep=srv_ep, fault=None)  # type: ignore[arg-type]


class Rollback(Exception):
    """Стенд откатывает транзакцию перехода."""


@dataclass
class Rig:
    tmp_path: Path
    kernel: Kernel
    clock: FakeClock
    state: State
    net: DnsNet
    names: dnsauth.Names
    http: FakeHttp
    resolve: Any
    configs: Any
    session: Any
    slots: Any
    store: Any
    engine: Any = None
    record: Any = None
    toy: bool = False
    host: list[str] = field(default_factory=lambda: [NAME])
    self_host: list[str] = field(default_factory=lambda: [""])
    pair_peer: list[Peer | None] = field(default_factory=lambda: [None])
    system: dict[str, list[str]] = field(default_factory=lambda: {NAME: [OWN], PEER_HOST: [PEER]})
    peer: list[St | None] = field(default_factory=lambda: [None])
    gateways: dict[int, str | None] = field(default_factory=dict)
    fenced: bool = False
    following: bool = False
    toy_log: list[Event] = field(default_factory=list)

    # ── настройка ────────────────────────────────────────────────────────────
    def configure(self, provider: str, token: str | None = None) -> "Rig":
        self.record.provider_put(provider)
        if token is not None:
            self.record.token_put(token)
        return self

    def address_host(self, addr: str = OWN) -> "Rig":
        """Вместо имени — адрес (записи нет)."""
        self.host[0] = addr
        return self

    def peer_says(self, host: str = PEER, you: str = "") -> "Rig":
        self.peer[0] = peer_st(host, you)
        return self

    # ── время ────────────────────────────────────────────────────────────────
    def advance(self, seconds: float) -> None:
        self.clock.shift(seconds=seconds)

    # ── движок ───────────────────────────────────────────────────────────────
    def record_events(self) -> list[str]:
        """События, которые автомат `record` принял (журнал переходов движка), по порядку."""
        rows = self.engine.trace(2000)
        return [ev for _at, machine, _src, ev, _dst, _rev in reversed(rows) if machine == "record"]

    def enter_step(self, to: str = PEER) -> None:
        """Автомат `record` — на шаге записи хода переезда."""
        self.engine.send("record", Event("out:point", Point(to=to, why="out")))     # type: ignore[arg-type]

    def own_seen(self, ip: str, host: str = NAME) -> None:
        """Переход по исходу резолва своего адреса — адрес в строке автомата."""
        self.engine.send("record", Event(EV_OWN_IP, OwnIpGot(host=host, ip=ip)))   # type: ignore[arg-type]

    def probed(self, *addrs: str, ttl: int = 60) -> None:
        """Переход по исходу пробы — последняя проба в строке автомата."""
        body = DnsProbed(name=NAME, addrs=tuple(sorted(addrs)), ttl=ttl, at=self.clock.moment())  # type: ignore[arg-type]
        self.engine.send("record", Event(EV_PROBE, body))

    def record_view(self) -> RecordView:
        return self.engine.view(RecordView)  # type: ignore[no-any-return]

    def changes(self) -> int:
        """Сколько строк базы изменено соединением теста (чтение ничего не пишет — число то же)."""
        return int(self.kernel.conn().total_changes)

    def failing_transition(self) -> "_TraceFails":
        """Внутри — любой переход движка откатывается (вставка строки журнала переходов отказывает)."""
        return _TraceFails(self.kernel)

    def rebuilt(self) -> Any:
        """Процесс перезапущен: новый движок и новый подпакет над той же базой и теми же соседями."""
        self.engine = engine_for(self)
        self.record = build_record(self)
        return self.record


class _TraceFails:
    def __init__(self, kernel: Kernel) -> None:
        self._kernel = kernel

    def __enter__(self) -> None:
        self._kernel.conn().execute("CREATE TEMP TRIGGER recordt_fail BEFORE INSERT ON rsv_trace "
                                    "BEGIN SELECT RAISE(ABORT, 'DUMMY rollback'); END")

    def __exit__(self, *exc: object) -> None:
        self._kernel.conn().execute("DROP TRIGGER IF EXISTS recordt_fail")


# ── игрушечные автоматы ──────────────────────────────────────────────────────
def _stay(id: str, src: tuple[str, ...], event: str, rig: Rig,
          change: Callable[[Row, Event], Row] | None = None,
          calls: Callable[[Event], list[Call]] | None = None) -> Transition[object]:
    def do(row: Row, ev: Event, facts: object) -> Next:
        rig.kernel.after_commit(lambda: rig.toy_log.append(ev))
        return Next(row=change(row, ev) if change is not None else row,
                    effects=calls(ev) if calls is not None else ())
    return Transition(id=id, src=src, event=event, guard=lambda r, e, f: True, do=do)


def _busy(row: Row, ev: Event, facts: object) -> Next:
    raise RecordRefused("busy")


def _toy_record(rig: Rig) -> MachineSpec[object]:
    def enter(row: Row, ev: Event) -> Row:
        body = ev.body
        assert isinstance(body, Point) and isinstance(row.data, RecordData)
        return replace(row, state="out", step="set", data=replace(row.data, to=body.to, why=body.why))

    def own(row: Row, ev: Event) -> Row:
        body = ev.body
        assert isinstance(body, OwnIpGot) and isinstance(row.data, RecordData)
        if body.ip is None:
            return row
        seen = OwnSeen(host=body.host, ip=body.ip, at=rig.clock.moment())   # type: ignore[arg-type]
        return replace(row, data=replace(row.data, own=seen))

    def probe(row: Row, ev: Event) -> Row:
        assert isinstance(ev.body, DnsProbed) and isinstance(row.data, RecordData)
        return replace(row, data=replace(row.data, probed=ev.body))

    def put(ev: Event) -> list[Call]:
        body = ev.body
        assert isinstance(body, Point)
        return [Call(DnsPut(to=body.to, why=body.why))] if body.to is not None else []

    def watch(ev: Event) -> list[Call]:
        assert isinstance(ev.body, WatchTick)
        return [Call(OwnIp()), Call(DnsProbe())] if ev.body.due else []

    busy = ("out/set", "back/set", "in/set")
    table: list[Transition[object]] = [
        Transition(id="T41", src=busy, event="button:dns_set_provider", guard=lambda r, e, f: True, do=_busy),
        Transition(id="T41b", src=busy, event="button:dns_set_token", guard=lambda r, e, f: True, do=_busy),
        _stay("T32", (), "button:dns_set_provider", rig),
        _stay("T33", (), "button:dns_set_token", rig),
        _stay("Tw", (), "tick:record_watch", rig, calls=watch),
        _stay("Tr", (), "button:record_return", rig),
        _stay("Tp", ("idle",), "out:point", rig, enter, calls=put),
        _stay("To", (), "effect:own_ip", rig, own),
        _stay("Tq", (), "effect:dns_probe", rig, probe),
        _stay("Tu", (), "effect:dns_put", rig),
    ]

    def first() -> Row:
        return Row(machine="record", state="idle", step="", episode="", epoch=0, rev=0,   # type: ignore[arg-type]
                   entered=T0.isoformat(timespec="seconds"), due=None, tries=0, why="", data=RecordData())  # type: ignore[arg-type]

    events = tuple(get_args(RecordTableEvent)) + tuple(get_args(RecordEvent))
    return MachineSpec(key="record", states=RECORD_STATES, events=events, table=tuple(table),
                       facts=lambda cur: {}, initial=first, data=RecordData)


def _record_view(row: Row) -> RecordView:
    data = row.data
    assert isinstance(data, RecordData)
    return RecordView(state=row.state, step=row.step, to=data.to or "", since=None, due=row.due,  # type: ignore[arg-type]
                      fault="", watch_told=data.watch.told is not None)


def _neighbours(engine: Machines, rig: Rig) -> None:
    """Игрушечные соседи с проекциями из флагов стенда."""
    def spec(key: str, state: str) -> MachineSpec[object]:
        return MachineSpec(key=key, states=(state,), events=(), table=(), facts=lambda cur: {},  # type: ignore[arg-type]
                           initial=initial(key, state), data=Data)

    def lead(row: Row) -> LeadView:
        fence = Fenced(since=T0.isoformat(timespec="seconds"), told=False, start=False, hold=False)  # type: ignore[arg-type]
        return LeadView(state="fenced" if rig.fenced else "leading", fenced=fence if rig.fenced else None,
                        adopted=0, armed=True, tie_since=None)

    def jrn(row: Row) -> JrnView:
        return JrnView(role="following" if rig.following else "holder", epoch=1,
                       holder="peer" if rig.following else "self", fence=(), applied=0, acked=0, capture=True)

    def out(row: Row) -> OutView:
        return OutView(state="home", step="", episode="", epoch=0, since=None, due=None, kind=None, why=None,
                       tg_checked=False)

    def back(row: Row) -> BackView:
        return BackView(state="idle", episode="", relay_until=None, forced=False, why=None, can_return=True,
                        hold_until=None)

    def inn(row: Row) -> InView:
        return InView(state="idle", episode="", epoch=0, since=None, kind=None, by=None, due=None, relay_until=None,
                      tg=None, keep=None, why=None)

    def right(row: Row) -> RightView:
        return RightView(state="mine", since=None, why=None, tries=0)

    engine.register(spec("quorum_lead", "leading"), view=lead)
    engine.register(spec("jrn_meta", "holder"), view=jrn)
    engine.register(spec("out", "home"), view=out)
    engine.register(spec("back", "idle"), view=back)
    engine.register(spec("in", "idle"), view=inn)
    engine.register(spec("right", "mine"), view=right)


def engine_for(rig: Rig) -> Machines:
    engine = Machines(rig.kernel, rig.clock.clock, Events(rig.kernel), lambda: "boot-1",
                      monotonic=rig.clock.monotonic)
    _neighbours(engine, rig)
    return engine


def build_record(rig: Rig) -> Any:
    from awgbot.agent.reserve.record import build
    record = build.build(rig.engine, rig.state, rig.configs, rig.session, rig.slots, rig.names, rig.http, rig.resolve,
                         kernel=rig.kernel, pair=rig.store, clock=rig.clock.clock, monotonic=rig.clock.monotonic)
    rig.engine.register(_toy_record(rig), view=_record_view)
    rig.toy = True
    build.bind(rig.engine, record)
    return record


def make(tmp_path: Path) -> Rig:
    kernel = kernel_db(tmp_path / "record.db")
    with kernel.tx(immediate=True) as cur:
        for table in fsm_store.TABLES:
            for statement in table.statements:
                cur.execute(statement)
    clock = FakeClock()
    state = State(kernel, "st_reserve", owner="reserve", strict=True, clock=clock.clock)
    net = DnsNet()
    names = dnsauth.Names(net, monotonic=clock.monotonic)
    http = FakeHttp(clock)
    resolve = fake_call(record_api.Resolve)
    configs = fake(configs_api.Api)
    session = fake(session_api.Session)
    slots = fake(slots_api.Api)
    store = fake(PairStore)
    rig = Rig(tmp_path=tmp_path, kernel=kernel, clock=clock, state=state, net=net, names=names, http=http,
              resolve=resolve, configs=configs, session=session, slots=slots, store=store)
    resolve.answer_with(lambda host, timeout: list(rig.system.get(host, [])))
    configs.answer_with("server_host", lambda: rig.host[0])
    configs.answer_with("own_host", lambda: rig.self_host[0] or rig.host[0])
    session.answer_with("peer_st", lambda: rig.peer[0])
    session.answer("you", None)
    session.answer("alive", True)
    slots.answer_with("list", lambda: [own_slot(n) for n in sorted(rig.gateways)])
    slots.answer_with("channel", lambda slot: channel(slot, rig.gateways.get(slot)))
    store.answer_with("peer", lambda **_: rig.pair_peer[0])
    store.answer("peer4", None)
    store.answer("paired", True)
    store.answer("peer_name", "Beta")
    rig.engine = engine_for(rig)
    rig.record = build_record(rig)
    return rig


__all__ = ["DEEP", "DP_A", "DP_NAME", "DUCK_NAME", "DYN_PASS", "DYN_SERVER", "DYN_URL", "DYN_USER", "DnsNet",
           "FOREIGN", "FakeHttp", "HttpCall", "NAME", "NEW", "NS_ADDR", "OWN", "PEER", "PEER_HOST", "Rig",
           "Rollback", "TOKEN", "build_record", "cf_error", "cf_routes", "channel", "dp_error", "dp_records",
           "dp_routes", "engine_for", "make", "own_slot", "peer_st", "silent"]
