"""Подъём сеанса канала пары (`reserve/session`) для тестов — все догадки о том, чего договор не называет, в одном месте.

Из договора (`session/api.py`, `session/model.py`): `Session(engine, kernel, store, compat, keys, pair_host, host,
parts, routes, peers, settings, net, clock, mono)` и `GuestLink` над `engine`, `host`, `net`, `zone`, `quorum`, `mono`
— сборкой `build.py` подпакета. Догадки (на стыке правится только этот файл):

1. Сеанс — `build.build(**аргументы)` по именам докстроки; если подпись знает `events`, ей передаётся очередь
   событий модуля (`EventLog` стенда — та же, что у движка). Гостевой канал — первая из функций `build.guest_link`,
   `build.build_guest`, `build.guestlink` того же файла, аргументы — по именам (`engine`, `host`, `net`, `zone`,
   `quorum`, `mono`; `clock` и `events` — если их знает подпись).
2. `engine` — настоящий движок автоматов (`fsm/machines.Machines`) над временной базой с таблицами каркаса
   (`fsm/store.TABLES`); автомат `session` регистрирует сборка подпакета (как и исполнителей `PairSay`, `GwSay`).
   Соседние автоматы, чьи проекции читает сеанс, стенд ставит игрушечными: `pair` (`PairView`: пара подтверждена,
   сопряжения нет — поля `Rig.pair_view`) и `in` (`InView` — что слать шлюзам основы словом `state`). Шаг старта
   модуля (`Engine.start()`) стенд делает после сборки, как шаг `reserve.start`.
3. `kernel` — ядро над той же базой; `settings` — `DictConf` над объявлениями `reserve` и `app.routing.link_channel_port`.
4. Роль в линке и адреса /30 — `store.peer().role` и `store.addrs()` (слушатель — пригласивший на своём адресе /30,
   клиент — принявший к адресу второй стороны), порт — `reserve.pair_channel_port`; интерфейс линка — `store.link()`.
   Сессии сопряжения стенд не поднимает: роли по приглашению (`Pairing.role`) сборка не получает.
5. Ключ подписи — `keys.channel_key()`; второй стороне тест выдаёт тот же ключ.
6. Долгая задача — форма `kernel.sched.Task.run(stop)`: если `run` принимает аргумент, ему передаётся событие
   остановки (`_pipe.MonoStop`: `wait(timeout)` считает подставными монотонными часами — пауза переподключения
   кончается сдвигом часов); иначе `run()` без аргументов, а остановка — тем же событием через сеть стенда
   (ожидания `accept`/`recv` снимаются).
7. `Conn.recv(timeout)`: за срок строки нет — `TimeoutError` (как у сокета со сроком); `None` — вторая сторона
   закрыла.
8. Ответное первое слово (`st` слушателя, `need_release` ответившего) тест подписывает нонсом начавшего
   (`REPLY_SIGNED_BY_PEER_NONCE`); ответное первое слово сеанса тест принимает с любой из двух подписей.
9. Собственный адрес сервера для сверки `st.you` второй стороны — `parts.about().host`.
10. Живость: «линк жив» — счётчик приёма `peers.link_live(link).rx`; непрочитанный счётчик — `HostRefused` из
    `link_live`. Адрес в ядре и рукопожатие — `link_live(link).endpoint`, `.handshake`; адрес в конфиге и «поднят» —
    `pair_host.state(link).endpoint`, `.up`; идёт ли смена ключей — `pair_host.state(link).rekey`.
11. Гостевой канал: стороны зоны — `zone.sides()`; сокет стороны — `host.guest_socket(addr, port)` (порт —
    `ZoneSide.chan`), слушатель над ним — `net.adopt(fd)`; ключ подписи слота — `wire.keys.guest_key(PSK стороны)`,
    PSK стороны стенд отдаёт методом `psk(slot)` объекта `zone` (в договоре `Zone` такого чтения нет — вопрос);
    слова `q*` шлюза — `quorum.guest_word_in(slot, word)`.
"""
from __future__ import annotations

import base64
import importlib
import inspect
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.host.errors import HostRefusal, HostRefused
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import LinkLive
from awgbot.agent.reserve.fsm import store as fsm_store
from awgbot.agent.reserve.fsm.machines import Machines
from awgbot.agent.reserve.fsm.table import MachineSpec, Row
from awgbot.agent.reserve.fsm.views import InView, PairView, SessionView
from awgbot.agent.reserve.model import SETTINGS as RESERVE_SETTINGS
from awgbot.agent.reserve.pair.api import PairHost
from awgbot.agent.reserve.pair.compat.api import Compat
from awgbot.agent.reserve.pair.keys.api import Keys
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.pair.store.model import Addrs
from awgbot.agent.reserve.pair.store.model import Peer as PeerRow
from awgbot.agent.reserve.quorum.api import Quorum
from awgbot.agent.reserve.session import api as session_api
from awgbot.agent.reserve.session.model import RECONNECT_JITTER, RECONNECT_S, StAbout, StMoves
from awgbot.agent.reserve.zone.api import Zone
from awgbot.agent.slots.model import CHANNEL_PORT as SLOT_CHANNEL_PORT
from awgbot.agent.wire import keys as wire_keys
from awgbot.agent.wire.pair import words
from awgbot.agent.wire.pair.st import St, StPkg
from awgbot.agent.wire.pair.words import ZoneSide
from awgbot.core.link.model import PairState
from awgbot.proto.release import LINE, VERSION
from tests5.kit import DictConf, EventLog, FakeClock, fake, kernel_db
from tests5.reserve.fsm._make import Data, initial

from ._pipe import FACT_S, QUIET_S, WAIT_S, MonoStop, Net, Peer, wait
from ._peer import GwSide, Side

REPLY_SIGNED_BY_PEER_NONCE = True

DECLARED = tuple(d for d in RESERVE_SETTINGS if not d.secret) + (SLOT_CHANNEL_PORT,)
SETTINGS: dict[str, object] = {"reserve.pair_channel_port": 8788, "reserve.suspect_seconds": 40,
                               "reserve.probe_seconds": 15, "app.routing.link_channel_port": 8787}
SUSPECT_S, PROBE_S = 40, 15

# данные-заглушки: ключ канала собран в коде словом DUMMY, адреса — документационные сети
KEY = b"DUMMY-PAIR-CHANNEL-KEY-32-BYTES!"
OTHER_KEY = b"DUMMY-FOREIGN-CHANNEL-KEY-32-BY!"
PEER = "Beta"
LINK = "awgp0"
CIDR = "198.51.100.4/30"
ACCEPTOR4, INVITER4 = words.pair_hosts(CIDR)            # принявший — первый хост /30, пригласивший — второй
PORT = 8788
OWN = "203.0.113.20"                                    # собственный адрес этого сервера для пользователей
CONF_EP = "203.0.113.7:51831"                           # адрес второй стороны в конфиге линка
KERNEL_EP = "203.0.113.8:51831"                         # где ядро видит её сейчас
ADMIN = ({"p": "telegram", "s": "100000001", "h": "admin_one"},)
PSK = base64.b64encode(b"DUMMY-GUEST-LINK-PSK-32-BYTES!!!").decode()
GW_SLOT = 3
ZONE_SIDE = ZoneSide(slot=GW_SLOT, pub=base64.b64encode(b"\x22" * 32).decode(), host=OWN, port=51900,
                     cidr="198.51.100.8/30", chan=8787, obf=())

ROUTED = tuple(k for k in words.KINDS if k not in ("hello", "need_release", "ack", "ping", "pong"))


def refusal(op: str = "peers.link_live", code: str = "failed", why: str = "read") -> HostRefused:
    return HostRefused(HostRefusal(op=op, code=code, why=why))   # type: ignore[arg-type]


def newer(line: str) -> str:
    """Старшая из двух линий («5.1.0» против «5.0.0»)."""
    return max(line, LINE, key=lambda v: tuple(int(x) for x in v.split(".")))


class Route:
    """Приёмник слова подпакета по протоколу `Route`: копит слова, может отказать исключением."""

    def __init__(self, kind: str, log: list[tuple[str, Any]], lock: threading.Lock) -> None:
        self.kind = kind
        self._log, self._lock = log, lock
        self.calls: list[Any] = []
        self.error: BaseException | None = None
        self.hook: Callable[[Any], None] | None = None

    def __call__(self, word: Any) -> None:
        with self._lock:
            self.calls.append(word)
            self._log.append((self.kind, word))
        if self.hook is not None:
            self.hook(word)
        if self.error is not None:
            raise self.error


class ZoneSeam:
    """Гостевая зона глазами гостевого канала: договор `Zone` (`fake`) и догадка «PSK стороны слота» (п. 11)."""

    def __init__(self) -> None:
        self.fake = fake(Zone)
        self.fake.answer("sides", (ZONE_SIDE,))
        self.psks: dict[int, str] = {GW_SLOT: PSK}

    def psk(self, slot: int) -> str:
        return self.psks[slot]

    def __getattr__(self, op: str) -> Any:
        if op.startswith("_"):
            raise AttributeError(op)
        return getattr(self.fake, op)


def about(**kw: Any) -> StAbout:
    base = StAbout(ready=True, name="Alpha", gen=2, ports=(51820,), host=OWN, admin=ADMIN, admin_opened=False,  # type: ignore[arg-type]
                   gw=True, tg_path=False, online=3, mem_free=512)
    return replace(base, **kw)


def moves(**kw: Any) -> StMoves:
    return replace(StMoves(out="home", inn="idle", ep="", healthy=True, can_return=True), **kw)


def peer_st(**kw: Any) -> St:
    """`st` второй стороны (её линия — своя у теста, выпуск — тот же)."""
    base = St(ready=True, name=PEER, version=VERSION, gen=2, ports=(51830,), host="beta.example.org", you="",
              admin=ADMIN, admin_opened=False, gw=True, tg_path=False, out="home", inn="idle", ep="",  # type: ignore[arg-type]
              pkg=StPkg(gen=0, fp=""), healthy=True, can_return=True, online=0, mem_free=0)
    return replace(base, **kw)


@dataclass
class Rig:
    tmp_path: Path
    kernel: Kernel
    clock: FakeClock
    events: EventLog
    engine: Machines
    conf: DictConf
    store: Any
    compat: Any
    keys: Any
    pair_host: Any
    host: Any
    parts: Any
    peers: Any
    routes: dict[str, Route]
    routed: list[tuple[str, Any]]
    stop: MonoStop
    net: Net
    role: str
    pair_view: PairView
    in_view: InView
    session: Any = None
    guest: Any = None
    zone: Any = None
    quorum: Any = None
    rx: int | None = 1000                     # счётчик приёма линка пары; None — `link_live` отказывает
    handshake_age: int | None = 30            # секунд с рукопожатия; None — рукопожатия не было
    kernel_ep: str | None = KERNEL_EP
    conf_ep: str | None = CONF_EP
    link_up: bool = True
    rekey: bool = False
    runners: list["Runner"] = field(default_factory=list)

    # ── сценарий ─────────────────────────────────────────────────────────────
    def set(self, who: Any, op: str, value: Any) -> "Rig":
        who.reset(op).answer(op, value)
        return self

    def unpaired(self) -> "Rig":
        self.set(self.store, "peer", None)
        self.set(self.store, "paired", False)
        self.set(self.store, "link", None)
        self.set(self.store, "addrs", None)
        self.set(self.store, "peer4", None)
        self.set(self.store, "self4", None)
        self.set(self.store, "peer_name", "")
        return self

    @property
    def self4(self) -> str:
        return INVITER4 if self.role == "inviter" else ACCEPTOR4

    @property
    def peer4(self) -> str:
        return ACCEPTOR4 if self.role == "inviter" else INVITER4

    def side(self, **kw: Any) -> Side:
        """Вторая сторона в роли, обратной роли сеанса."""
        me = "acceptor" if self.role == "inviter" else "inviter"
        return Side(KEY, me, self.clock, reply_signed=REPLY_SIGNED_BY_PEER_NONCE, **kw)   # type: ignore[arg-type]

    def view(self) -> SessionView:
        return self.engine.view(SessionView)

    # ── долгая задача ────────────────────────────────────────────────────────
    def run(self) -> "Runner":
        r = Runner(self.session, self.stop, "reserve.pair_link")
        self.runners.append(r)
        return r

    def run_guest(self) -> "Runner":
        r = Runner(self.guest, self.stop, "reserve.guest_link")
        self.runners.append(r)
        return r

    def halt(self) -> None:
        self.stop.set()
        self.net.tick()
        for r in self.runners:
            r.thread.join(WAIT_S)

    # ── открыть сессию ───────────────────────────────────────────────────────
    def connect(self) -> tuple[Peer, Side]:
        """Тест — вторая сторона: соединение есть (сеанс-слушатель — тест набирает; сеанс-клиент — тест принимает)."""
        if self.role == "inviter":
            return self.net.dial(self.self4, PORT), self.side()
        return self.net.accept_dial(), self.side()

    def open(self, st: St | None = None) -> tuple[Peer, Side, Any]:
        """Открыть обычную сессию одной линии; ответ — соединение, вторая сторона и первое `st` сеанса."""
        peer, side = self.connect()
        if self.role == "inviter":
            peer.send(side.first(words.Hello(version=VERSION, line=LINE)))
            mine = side.take(peer.line())
            peer.send(side.word(st or peer_st()))
        else:
            side.take(peer.line())                    # hello сеанса
            peer.send(side.first(st or peer_st()))
            mine = side.take(peer.line())
        if not wait(lambda: self.view().up):
            raise AssertionError("сессия не открылась (строка автомата session не «up»)")
        return peer, side, mine

    def redial(self, n: int, tries: int = 4) -> bool:
        """Клиент набрал адрес `n`-й раз: подставные часы сдвигаются на самый длинный шаг переподключения, пока он
        не наберёт (пауза могла начаться уже после прошлого сдвига) — не больше `tries` шагов."""
        step = RECONNECT_S * (1 + RECONNECT_JITTER) + 5
        for _ in range(tries):
            if self.net.wait_dials(n, QUIET_S):
                return True
            self.clock.shift(seconds=step)
            self.net.tick()
        return self.net.wait_dials(n, FACT_S)

    # ── такты ────────────────────────────────────────────────────────────────
    def live_tick(self, seconds: float = 5, *, grow: bool = False) -> None:
        """Такт `reserve.liveness` через `seconds`; `grow` — счётчик приёма линка вырос (keepalive идёт)."""
        if grow and self.rx is not None:
            self.rx += 148
        self.clock.shift(seconds=seconds)
        self.net.tick()
        self.session.liveness()

    @staticmethod
    def drain(peer: Peer, side: Side, quiet: float = QUIET_S) -> list[Any]:
        """Все слова, которые сеанс прислал, пока он не замолчал на `quiet` настоящих секунд (только для «больше
        ничего не пришло»: сам факт слова ловится без ожидания)."""
        out: list[Any] = []
        while True:
            try:
                line = peer.line(quiet)
            except AssertionError:
                return out
            if not line:
                return out
            out.append(side.take(line))

    def endpoint_tick(self, seconds: float = 15) -> None:
        self.clock.shift(seconds=seconds)
        self.net.tick()
        self.session.endpoint_tick()

    def rebuild(self) -> Any:
        """Процесс перезапущен: новый движок и новый сеанс над той же базой и теми же соседями."""
        self.stop.clear()
        self.runners.clear()
        self.engine = _engine(self.kernel, self.clock, self.events)
        _neighbour_machines(self)
        self.session = build_session(self)
        self.engine.start()
        return self.session


class Runner:
    """Долгая задача в своём потоке (как её запускает ядро): `run(stop)` либо `run()` (догадка 6)."""

    def __init__(self, task: Any, stop: threading.Event, name: str) -> None:
        self.task = task
        self.stop = stop
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._body, name=name, daemon=True)
        self.thread.start()

    def _body(self) -> None:
        try:
            fn = self.task.run
            if inspect.signature(fn).parameters:
                fn(self.stop)
            else:
                fn()
        except BaseException as e:            # noqa: BLE001 — сбой задачи виден тесту на остановке
            self.error = e

    def halt(self) -> bool:
        self.stop.set()
        self.thread.join(WAIT_S)
        return not self.thread.is_alive()


def _engine(kernel: Kernel, clock: FakeClock, events: EventLog) -> Machines:
    return Machines(kernel, clock.clock, events, lambda: "boot-1", monotonic=clock.monotonic)   # type: ignore[arg-type]


def _toy(key: str, state: str) -> MachineSpec[Any]:
    return MachineSpec(key=key, states=(state,), events=(), table=(), facts=lambda cur: {},   # type: ignore[arg-type]
                       initial=initial(key, state), data=Data)


def _neighbour_machines(rig: Rig) -> None:
    def pair_view(row: Row) -> PairView:
        return rig.pair_view

    def in_view(row: Row) -> InView:
        return rig.in_view
    rig.engine.register(_toy("pair", "linked"), view=pair_view)
    rig.engine.register(_toy("in", "idle"), view=in_view)


def _call(fn: Callable[..., Any], args: dict[str, Any], extras: dict[str, Any]) -> Any:
    params = inspect.signature(fn).parameters
    named = dict(args)
    named.update({k: v for k, v in extras.items() if k in params})
    return fn(**named)


def build_session(rig: Rig) -> Any:
    from awgbot.agent.reserve.session import build    # лениво: тела может ещё не быть
    args: dict[str, Any] = dict(engine=rig.engine, kernel=rig.kernel, store=rig.store, compat=rig.compat,
                                keys=rig.keys, pair_host=rig.pair_host, host=rig.host, parts=rig.parts,
                                routes=dict(rig.routes), peers=rig.peers, settings=rig.conf, net=rig.net,
                                clock=rig.clock.clock, mono=rig.clock.monotonic)
    return _call(build.build, args, dict(events=rig.events))


def build_guest(rig: Rig) -> Any:
    from awgbot.agent.reserve.session import build
    fn = next(getattr(build, n) for n in ("guest_link", "build_guest", "guestlink") if hasattr(build, n))
    args: dict[str, Any] = dict(engine=rig.engine, host=rig.host, net=rig.net, zone=rig.zone, quorum=rig.quorum,
                                mono=rig.clock.monotonic)
    return _call(fn, args, dict(clock=rig.clock.clock, events=rig.events, settings=rig.conf))


def _schema(kernel: Kernel) -> None:
    tables = list(fsm_store.TABLES)
    try:                                                 # свои таблицы подпакета, если тело их объявит
        tables += list(importlib.import_module("awgbot.agent.reserve.session.schema").TABLES)
    except (ImportError, AttributeError):
        pass
    with kernel.tx(immediate=True) as cur:
        for table in tables:
            for statement in table.statements:
                cur.execute(statement)


def make(tmp_path: Path, *, role: str = "inviter", settings: dict[str, object] | None = None,
         build: bool = True) -> Rig:
    kernel = kernel_db(tmp_path / "session.db")
    _schema(kernel)
    clock = FakeClock()
    events = EventLog("reserve", kernel=kernel)
    conf = DictConf(DECLARED, {**SETTINGS, **(settings or {})})
    stop = MonoStop(clock)
    net = Net(clock, stop)
    lock = threading.Lock()
    routed: list[tuple[str, Any]] = []
    routes = {k: Route(k, routed, lock) for k in ROUTED}

    store = fake(PairStore)
    compat = fake(Compat)
    keys = fake(Keys)
    pair_host = fake(PairHost)
    host = fake(session_api.SessionHost)
    parts = fake(session_api.StParts)
    peers = fake(peers_api.Api)

    rig = Rig(tmp_path=tmp_path, kernel=kernel, clock=clock, events=events, engine=_engine(kernel, clock, events),
              conf=conf, store=store, compat=compat, keys=keys, pair_host=pair_host, host=host, parts=parts,
              peers=peers, routes=routes, routed=routed, stop=stop, net=net, role=role,
              pair_view=PairView(state="linked", role=role, id="", peer=PEER, expires=None, sessions=1,  # type: ignore[arg-type]
                                 confirmed=True),
              in_view=InView(state="idle", episode="", epoch=0, since=None, kind=None, by=None, due=None,
                             relay_until=None, tg=None, keep=None, why=None))
    self4, peer4 = (INVITER4, ACCEPTOR4) if role == "inviter" else (ACCEPTOR4, INVITER4)
    store.answer("peer", PeerRow(name=PEER, host="beta.example.org", link=LINK, cidr=CIDR, pair_port=51830,  # type: ignore[arg-type]
                              peer_port=51831, role=role, bot="beta_bot", created=clock.moment()))  # type: ignore[arg-type]
    store.answer("paired", True)
    store.answer("peer_name", PEER)
    store.answer("link", LINK)
    store.answer("addrs", Addrs(self4=self4, peer4=peer4))     # type: ignore[arg-type]
    store.answer("peer4", peer4)
    store.answer("self4", self4)
    compat.answer_with("release", lambda peer_line: (None if not peer_line or peer_line == LINE else
                                                     (newer(peer_line), "me" if newer(peer_line) != LINE else "peer")))
    keys.answer("channel_key", KEY)
    pair_host.answer_with("state", lambda iface: PairState(conf=True, up=rig.link_up, stamp=None,
                                                           endpoint=rig.conf_ep, rekey=rig.rekey))   # type: ignore[arg-type]
    pair_host.answer("endpoint_put", None)
    fds = iter(range(40, 400))
    host.answer_with("guest_socket", lambda addr, port: next(fds))
    parts.answer("about", about())
    parts.answer("moves", moves())
    parts.answer("pkg", StPkg(gen=0, fp=""))
    for op in ("jrn", "quo", "rfp", "exposed", "zone"):
        parts.answer(op, None)

    def link_live(iface: str) -> LinkLive:
        if rig.rx is None:
            raise refusal()
        hs = None if rig.handshake_age is None else clock.clock.moment(clock.now() - _seconds(rig.handshake_age))
        return LinkLive(handshake=hs, rx=rig.rx, tx=0, endpoint=rig.kernel_ep)   # type: ignore[arg-type]
    peers.answer_with("link_live", link_live)

    rig.zone = ZoneSeam()
    rig.quorum = fake(Quorum)
    rig.quorum.answer("guest_word_in", None)
    _neighbour_machines(rig)
    if build:
        rig.session = build_session(rig)
        rig.engine.start()
    return rig


def _seconds(n: int) -> Any:
    from datetime import timedelta
    return timedelta(seconds=n)


def guest_key(slot: int = GW_SLOT) -> bytes:
    return wire_keys.guest_key(PSK)


def gw_side() -> Callable[[FakeClock], GwSide]:
    return lambda clock: GwSide(guest_key(), clock)


__all__ = ["ACCEPTOR4", "ADMIN", "CIDR", "CONF_EP", "DECLARED", "FACT_S", "GW_SLOT", "INVITER4", "KERNEL_EP", "KEY",
           "LINE", "LINK", "OTHER_KEY", "OWN", "PEER", "PORT", "PROBE_S", "QUIET_S", "ROUTED", "Rig", "Route",
           "Runner", "SUSPECT_S", "VERSION", "WAIT_S", "ZONE_SIDE", "about", "build_guest", "build_session",
           "guest_key", "make", "moves", "newer", "peer_st", "refusal", "wait"]
