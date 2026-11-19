"""Как тесты поднимают модуль `gw.reserve` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора: `gw/reserve/api.py` (8 операций; такты `gw.reserve.tick` и `gw.reserve.quorum`, долгие задачи
`gw.reserve.guest` и `gw.reserve.probes`), `gw/reserve/model.py` (типы, сроки, три настройки); соседи — `gw.host.api.Api`
(`uplink_follow`, `uplink`, `link`, `link_peer`, `link_peer_put`, `env`), `gw.channel.api.Api` (`send`, `state`),
порт `gw.channel.api.Part` (исполняет модуль), `channels.telegram.api.Api` (`networks`, `adapter`); служба хоста —
`core.link` (`gw_rsv_*`), `core.zone` (`quo_*`), `core.net.socket`; провод — `wire/pair/guest.py`,
`wire/quorum/**`, `wire/gwchan/{doc,prints,check_conf}.py`; алгоритм — `agent/quorum` (`Timing()`).

Догадки (на стыке правится только этот файл):
- сборка — `gw/reserve/build.py::build(base, *, host, gw_host, channel, telegram, monotonic, spread, dial, dgram,
  record, uplink_probe) -> Built[Api]`;
- сторона хоста — `gw.reserve._host.Core(client)` (или `_host.core.Core`, если `_host` — пакет);
- исполнение порта `gw.channel.Part` — `gw/reserve/serves.py::Part(api)` над исполнителем `Api` модуля;
- `monotonic` — монотонные часы (`FakeClock.monotonic`); `spread(нижняя, верхняя)` — разброс (тест даёт середину);
- `dial(addr, port) -> socket` — соединение клиента гостевого канала: адрес — сторона зоны в /30 линка к резерву
  (`wire.gwchan.link.link_hosts(...)[0]` по `Address` конфига), порт — `chan` раздела, без него — настройка
  `GUEST_PORT`; служба хоста гостевому клиенту не нужна (назначение `net.socket(guest_channel)` — слушатель зоны
  резерва, а не клиент шлюза);
- рукопожатие гостевого канала — по договору провода (`wire/pair/guest.py`, `wire/_shape.ENVELOPE`): нонс стороны —
  поле `nonce` конверта в её первом слове (`hello` шлюза подписан без нонса; первое слово резерва — `state`, `addr`
  или `need_release` — подписано нонсом шлюза); дальше подпись — нонсом получателя. Догадка только одна: `seq`
  подставного резерва растёт с 1;
- сокеты зондов: задача `gw.reserve.probes` берёт дескриптор у службы хоста (`net.socket(purpose="quo_probe",
  addr=<адрес зонда из конфига раздела>)`) и оборачивает его `dgram(fd)` (поверхность — `_peer.Dgram`); проба идёт
  на ответчик `wire.quorum.addrs.responder_addr(l, clone)` и порт раздела;
- факт записи DNS — `record(name) -> tuple[адрес, ...] | None` (ответ авторитетного сервера; `None` — не узнать);
  «пользователи у резерва» по записи — запись называет адрес резерва (хост `Endpoint` линка к резерву), а не основы;
- проба аплинка в обходе Telegram — `uplink_probe() -> bool | None` (`None` — проба не состоялась);
- перезапуск агента — новая сборка над той же базой (`Rig.restart`).
"""
from __future__ import annotations

import base64
import contextlib
import importlib
import socket
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterator

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import Adapter, Networks
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import State
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.host.model import Env, Followed, Link, LinkPeer, Uplink
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.wiring import Base
from awgbot.agent.wire.gwchan.check_conf import check_quorum, check_reserve
from awgbot.agent.wire.gwchan.doc import LinkConf, QuorumPoint, QuorumSection, ReserveSection
from awgbot.core.link.model import RsvState, Transfer
from awgbot.core.model import Ran
from awgbot.core.zone.model import QuoIface, QuoState
from tests5.kit import FakeClock, FakeHost, Stand, fake, stand
from tests5.kit.conf import DictConf
from tests5.kit.db import module_def
from tests5.kit.events import EventLog
from tests5.kit.sched import ManualSched
from tests5.kit.stand import _order

from ._peer import WAIT_S, Dgram, Reserve

MODULE = "gw.reserve"
HANDSHAKE = {"nonce_field": "nonce"}     # поле конверта с нонсом стороны (`wire/_shape.ENVELOPE`)

# ── заглушки (ключи — сборкой в коде; адреса — документационные) ─────────────
PRIV = base64.b64encode(b"\x11" * 32).decode()
PUB = base64.b64encode(b"\x22" * 32).decode()
PSK = base64.b64encode(b"\x33" * 32).decode()
PSK2 = base64.b64encode(b"\x44" * 32).decode()
RSV_IP = "198.51.100.20"                 # резерв: хост Endpoint линка к резерву
PRIMARY_IP = "203.0.113.10"              # свой сервер (основа)
NEW_IP = "203.0.113.77"                  # подсказанный новый адрес своего сервера
RECORD = "vpn.example.org"
LINK_NET = "10.99.2.0/30"
ZONE_SIDE, GW_SIDE = "10.99.2.1", "10.99.2.2"
ZONE_NETS = ("10.99.2.0/30", "10.66.0.0/24")
CHAN = 8790
NAME, PEER = "Alpha", "Beta"
SLOT = 3
NODE = "a3"
LINE = "a"
E = 12                                   # эпоха линии в разделе
G = 4                                    # поколение состава
POINT_Y = "cd" * 16
QF = "0123456789abcdef"
H_ADDR = "169.254.88.7"                  # адрес зонда a3 линии a (wire.quorum.addrs.node_addr)
R_ADDR = "169.254.88.71"                 # адрес зонда к клону у второй стороны
H_RESP, R_RESP = "169.254.88.1", "169.254.88.2"
QPORT = 8789
TG_OUT = ("149.154.160.0/20", "91.108.4.0/22")


def rsv_conf(*, endpoint: str = RSV_IP, psk: str = PSK, allowed: str = ", ".join(ZONE_NETS)) -> str:
    return ("[Interface]\n"
            f"PrivateKey = {PRIV}\n"
            f"Address = {GW_SIDE}/30\n"
            "Table = off\n\n"
            "[Peer]\n"
            f"PublicKey = {PUB}\n"
            f"PresharedKey = {psk}\n"
            f"Endpoint = {endpoint}:51821\n"
            f"AllowedIPs = {allowed}\n"
            "PersistentKeepalive = 25\n")


def section(**over: Any) -> ReserveSection:
    """Раздел `reserve`, прошедший проверку формы (как его отдаёт `gw.cfg`)."""
    conf = over.pop("conf", None) or rsv_conf()
    base = ReserveSection(self=PRIMARY_IP, state="idle", move=0, name=NAME, slot=SLOT, record=RECORD,
                          peer_host=PRIMARY_IP, chan=CHAN, tg=True, peer_name=PEER, link=LinkConf(conf=conf))
    return check_reserve(replace(base, **over))


def probe_conf(addr: str, resp: str, endpoint: str) -> str:
    return ("[Interface]\n"
            f"PrivateKey = {PRIV}\n"
            f"Address = {addr}/32\n\n"
            "[Peer]\n"
            f"PublicKey = {PUB}\n"
            f"Endpoint = {endpoint}:51820\n"
            f"AllowedIPs = {resp}/32\n"
            "PersistentKeepalive = 25\n")


def qsection(*, clone: bool = True, point: bool = True, q_gen: int = 2, y: str = POINT_Y, members: tuple[str, ...] =
             ("a", "b", NODE, "a4"), timing: dict[str, int] | None = None, e: int = E, g: int = G) -> QuorumSection:
    """Раздел `quorum`, прошедший проверку формы: линия `a`, узел шлюза `a3`, зонд к серверу и (по желанию) к клону."""
    probes = {"h": probe_conf(H_ADDR, H_RESP, PRIMARY_IP)}
    if clone:
        probes["r"] = probe_conf(R_ADDR, R_RESP, RSV_IP)
    pt = QuorumPoint(x=3, y=y, q_gen=q_gen, qf=QF) if point else QuorumPoint(x=0, y="", q_gen=0, qf="")
    return check_quorum(QuorumSection(l=LINE, g=g, members=members, t=2, port=QPORT, e=e, probes=probes,  # type: ignore[arg-type]
                                      point=pt, timing=dict(timing or {})))


def ran(how: str | None = None, *, why: str | None = None, text: str = "") -> Ran[Any]:
    if why is not None:
        return Ran(end="refused", why=why, text=text)          # type: ignore[arg-type]
    return Ran(end="ok", how=how, text=text)                  # type: ignore[arg-type]


# ── служба хоста ──────────────────────────────────────────────────────────────
class HostScene:
    """Линк к резерву и зонды глазами службы хоста: состояние меняют вызовы модуля; счётчик приёма линка растёт
    на каждом чтении, пока `alive`."""

    def __init__(self, net: "Net") -> None:
        self.host = FakeHost()
        self.net = net
        self.conf = self.up = self.open = self.tg = False
        self.sources: tuple[str, ...] = ()
        self.present = True
        self.alive = True
        self.rx = 1000
        self.tx = 500
        self.quo: dict[str, QuoIface] = {}
        self.fds = 100
        h = self.host
        h.answer_with("link.gw_rsv_state", lambda: RsvState(conf=self.conf, up=self.up, open=self.open,
                                                             sources=self.sources, tg=self.tg))   # type: ignore[arg-type]
        h.answer_with("link.gw_rsv_transfer", self._transfer)
        h.answer_with("link.gw_rsv_up", self._up)
        h.answer_with("link.gw_rsv_put", self._put)
        h.answer_with("link.gw_rsv_reassert", lambda: ran("done"))
        h.answer_with("link.gw_rsv_tg", self._tg)
        h.answer_with("zone.quo_state", lambda env: QuoState(ns=bool(self.quo), ifaces=tuple(self.quo.values())))
        h.answer_with("zone.quo_up", self._quo_up)
        h.answer_with("zone.quo_down", self._quo_down)
        h.answer_with("zone.quo_wipe", self._quo_wipe)
        h.answer_with("net.socket", self._socket)

    def _transfer(self) -> Transfer:
        if self.present and self.alive:
            self.rx += 4096
            self.tx += 512
        return Transfer(present=self.present, rx=self.rx, tx=self.tx)    # type: ignore[arg-type]

    def _up(self, conf: Any, admin_ips: Any) -> Ran[Any]:
        self.conf = self.up = True
        return ran("up")

    def _put(self, step: str, sources: tuple[str, ...] = ()) -> Ran[Any]:
        if step == "open":
            self.open, self.sources = True, tuple(sources)
            return ran("opened")
        self.open, self.sources = False, ()
        if step == "down":
            self.up = False
            return ran("down")
        if step == "remove":
            self.conf = self.up = False
            return ran("removed")
        return ran("closed")

    def _tg(self, on: bool) -> Ran[Any]:
        self.tg = on
        return ran("on" if on else "off")

    def _quo_up(self, env: Any, name: str, probe: Any, port: Any) -> Ran[Any]:
        self.quo[name] = QuoIface(name=name, conf=True, up=True, handshake_age=5)   # type: ignore[arg-type]
        return ran("up")

    def _quo_down(self, env: Any, name: str) -> Ran[Any]:
        self.quo.pop(name, None)
        return ran("done")

    def _quo_wipe(self, env: Any) -> Ran[Any]:
        self.quo.clear()
        return ran("done")

    def _socket(self, purpose: str, addr: str | None = None, port: int | None = None, iface: str | None = None) -> int:
        assert purpose == "quo_probe", f"сокет назначения {purpose!r} у стороны шлюза резерва не ожидался"
        self.fds += 1
        self.net.dgrams[self.fds] = Dgram(self.fds, str(addr))
        return self.fds

    def ops(self, prefix: str = "") -> list[str]:
        return [op for op in self.host.ops() if op.startswith(prefix)]


# ── сеть модуля (швы сборки) ──────────────────────────────────────────────────
class Net:
    """Швы сети: соединение гостевого канала (`dial`), обёртка сокета зонда (`dgram`), факт записи (`record`),
    проба аплинка (`uplink_probe`)."""

    def __init__(self) -> None:
        self.dials: list[tuple[str, int]] = []
        self.ends: list[socket.socket] = []
        self.dgrams: dict[int, Dgram] = {}
        self.record_answer: tuple[str, ...] | None = (PRIMARY_IP,)
        self.records: list[str] = []
        self.uplink_answers: list[bool | None] = []
        self.refuse_dial = False
        self._dialed = threading.Condition()

    def dial(self, addr: str, port: int, *args: Any, **kw: Any) -> socket.socket:
        with self._dialed:
            self.dials.append((str(addr), int(port)))
            if self.refuse_dial:
                self._dialed.notify_all()
                raise ConnectionRefusedError("резерв не принимает")
            mine, theirs = socket.socketpair()
            self.ends.append(theirs)
            self._dialed.notify_all()
            return mine

    def wait_dial(self, count: int) -> socket.socket:
        with self._dialed:
            ok = self._dialed.wait_for(lambda: len(self.dials) >= count, timeout=WAIT_S)
        assert ok, "клиент гостевого канала не позвонил резерву"
        return self.ends[count - 1]

    def dgram(self, fd: int) -> Dgram:
        return self.dgrams[int(fd)]

    def by_addr(self, addr: str) -> list[Dgram]:
        return [d for d in self.dgrams.values() if d.addr == addr]

    def record(self, name: str) -> tuple[str, ...] | None:
        self.records.append(name)
        return self.record_answer

    def uplink_probe(self) -> bool | None:
        return self.uplink_answers.pop(0) if self.uplink_answers else False


# ── соседи ────────────────────────────────────────────────────────────────────
def link_fact(*, fresh: bool = True, peer: str | None = PRIMARY_IP, at: str = "2026-01-15T12:00:00+03:00") -> Link:
    return Link(up=True, alive=fresh, handshake="fresh" if fresh else "stale", age=20 if fresh else 900,  # type: ignore[arg-type]
                rx=10_000, tx=5_000, addr=f"{GW_SIDE}/30", peer=peer if fresh else None, month="2026-01",   # type: ignore[arg-type]
                month_rx=10_000, month_tx=5_000, at=at)                                                       # type: ignore[arg-type]


def uplink_fact(*, age: int = 20, endpoint: str = "wg.example.org", is_ip: bool = False) -> Uplink:
    return Uplink(iface="awgup", handshake="fresh" if age < 180 else "stale", age=age, endpoint=endpoint,  # type: ignore[arg-type]
                  endpoint_is_ip=is_ip, device="ab12cd34", rule=True, route=True)


def env_fact() -> Env:
    return Env(client_subnet="10.8.0.0/24", link_if="awglink", admin_ips=("10.8.0.2",), lan_mode=False,   # type: ignore[arg-type]
               lan_subnets=(), peer_lan_nets=(), resolver="10.8.0.1", channel_port=8787)                  # type: ignore[arg-type]


def neighbours() -> tuple[Any, Any, Any]:
    gw = fake(gwhost_api.Api)
    gw.answer("link", link_fact())
    gw.answer("uplink", uplink_fact())
    gw.answer("env", env_fact())
    gw.answer("link_peer", LinkPeer(pub=PUB, addr=PRIMARY_IP, port=51820, handshake=None))      # type: ignore[arg-type]
    gw.answer("link_peer_put", True)
    gw.answer("uplink_follow", Followed(state="same"))
    ch = fake(channel_api.Api)
    ch.answer("send", True)
    ch.answer("state", State(online=True, since=None, joining=False, need=None, need_here=False))
    tg = fake(telegram_api.Api)
    tg.answer("networks", Networks(core=(), learned=(), out=TG_OUT))       # type: ignore[arg-type]
    tg.answer("adapter", Adapter(on=True, number=1, handle="gw_bot", name="Gw"))
    return gw, ch, tg


def _host_side(client: Any) -> Any:
    try:
        mod = importlib.import_module("awgbot.agent.gw.reserve._host.core")
    except ModuleNotFoundError:
        mod = importlib.import_module("awgbot.agent.gw.reserve._host")
    return mod.Core(client)


def _spread(lo: float, hi: float) -> float:
    return (lo + hi) / 2


class Rig:
    """Модуль `gw.reserve` своей сборкой над подставными соседями, службой хоста и сетью."""

    def __init__(self, tmp_path: str | Path, *, settings: dict[str, object] | None = None,
                 clock: FakeClock | None = None) -> None:
        self.tmp = Path(tmp_path)
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.settings = dict(settings or {})
        self.clock = clock or FakeClock()
        self.net = Net()
        self.scene = HostScene(self.net)
        self.host = self.scene.host
        self.gw, self.channel, self.telegram = neighbours()
        self._threads: list[tuple[threading.Thread, threading.Event]] = []
        self.reserves: list[Reserve] = []
        self.st: Stand = self._build(fresh=True)

    # ── сборка ───────────────────────────────────────────────────────────────
    def _deps(self) -> dict[str, Any]:
        return dict(host=_host_side(self.host), gw_host=self.gw, channel=self.channel, telegram=self.telegram,
                    monotonic=self.clock.monotonic, spread=_spread, dial=self.net.dial, dgram=self.net.dgram,
                    record=self.net.record, uplink_probe=self.net.uplink_probe)

    def _build(self, *, fresh: bool) -> Stand:
        from awgbot.agent.gw.reserve import build as reserve_build
        if fresh:
            return stand(reserve_build.build, MODULE, self.tmp, role="gateway", settings=self.settings,
                         clock=self.clock, **self._deps())
        # перезапуск: та же база, новая сборка (память процесса — заново)
        definition = module_def(MODULE)
        conf = DictConf(tuple(getattr(definition.model, "SETTINGS", ())), self.settings)
        kernel = Kernel(self.tmp / "agent.db")
        kernel.rehook()
        events = EventLog(MODULE, kernel=kernel, strict=True)
        sched = ManualSched(MODULE, role="gateway", order=_order("gateway"))
        actor: list[str | None] = [None]
        base = Base(role="gateway", kernel=kernel, clock=self.clock.clock, events=events, conf=conf,
                    timer=sched.timer(), actor=lambda: actor[0], strict=True)
        built = reserve_build.build(base, **self._deps())
        own = built[0] if isinstance(built, tuple) else built
        sched.add_all(own.jobs)
        kernel.on_commit(sched.committed)
        conf.on_change = sched.setting_changed
        return Stand(own, (), base, kernel, self.clock, events, conf, sched, definition, actor)

    def restart(self) -> "Rig":
        """Агент перезапущен: та же база, хост, соседи и сеть; задачи прежнего процесса остановлены."""
        self.stop_tasks()
        self.st = self._build(fresh=False)
        return self

    # ── операции и такты ─────────────────────────────────────────────────────
    @property
    def api(self) -> Any:
        return self.st.api

    @property
    def events(self) -> EventLog:
        return self.st.events                                   # type: ignore[return-value]

    def part(self) -> Any:
        from awgbot.agent.gw.reserve import serves as reserve_serves
        return reserve_serves.Part(self.st.api)

    def word(self, kind: str, **body: Any) -> None:
        """Слово своего сервера каналом конфигурации — вызовом порта `Part` (тело — как отдаёт канал)."""
        body.setdefault("l", LINE)
        self.part().words()[kind](body)

    def tick(self, seconds: float = 0) -> Any:
        if seconds:
            self.clock.shift(seconds=seconds)
        return self.st.tick("gw.reserve.tick")

    def qtick(self, seconds: float = 0) -> Any:
        if seconds:
            self.clock.shift(seconds=seconds)
        return self.st.tick("gw.reserve.quorum")

    def put(self, sec: ReserveSection | None = None, **over: Any) -> Any:
        return self.api.section_put(sec if sec is not None else section(**over))

    def qput(self, sec: QuorumSection | None = None, **over: Any) -> Any:
        return self.api.quorum_put(sec if sec is not None else qsection(**over))

    # ── долгие задачи ────────────────────────────────────────────────────────
    def _task(self, name: str) -> Any:
        tasks = {t.name: t for t in self.st.built.tasks}
        assert name in tasks, f"долгой задачи {name!r} нет (есть {sorted(tasks)})"
        return tasks[name]

    def start_task(self, name: str) -> threading.Event:
        task, stop = self._task(name), threading.Event()
        th = threading.Thread(target=task.run, args=(stop,), name=name, daemon=True)
        th.start()
        self._threads.append((th, stop))
        return stop

    def stop_tasks(self) -> None:
        for th, stop in self._threads:
            stop.set()
        for d in self.net.dgrams.values():
            d.close()
        for s in self.net.ends:
            with contextlib.suppress(OSError):
                s.close()
        for th, _ in self._threads:
            th.join(WAIT_S)
        self._threads.clear()

    def guest(self, *, hello: bool = True) -> Reserve:
        """Поднять задачу гостевого канала и принять её соединение подставным резервом."""
        count = len(self.net.dials) + 1
        if not any(t.name == "gw.reserve.guest" and t.is_alive() for t, _ in self._threads):
            self.start_task("gw.reserve.guest")
        end = self.net.wait_dial(count)
        rsv = Reserve(end, PSK, nonce_field=HANDSHAKE["nonce_field"], now=lambda: self.clock.now().timestamp())
        self.reserves.append(rsv)
        if hello:
            rsv.accept_hello()
        return rsv

    def probes(self) -> None:
        """Поднять задачу сокетов зондов и дождаться, что её читатель встал."""
        self.start_task("gw.reserve.probes")

    def dgram(self, addr: str = H_ADDR) -> Dgram:
        for _ in range(int(WAIT_S / 0.01)):
            got = [d for d in self.net.by_addr(addr) if not d.closed]
            if got and got[-1].wait_reader():
                return got[-1]
            threading.Event().wait(0.01)
        raise AssertionError(f"сокет зонда с адресом {addr} не открыт задачей зондов")

    @contextlib.contextmanager
    def running(self) -> Iterator["Rig"]:
        try:
            yield self
        finally:
            self.stop_tasks()


__all__ = ["CHAN", "E", "G", "GW_SIDE", "H_ADDR", "H_RESP", "HostScene", "LINE", "MODULE", "NAME", "NEW_IP",
           "NODE", "Net", "PEER", "POINT_Y", "PRIMARY_IP", "PSK", "PSK2", "QF", "QPORT", "RECORD", "RSV_IP",
           "R_ADDR", "R_RESP", "Rig", "SLOT", "TG_OUT", "ZONE_NETS", "ZONE_SIDE", "env_fact", "link_fact",
           "neighbours", "probe_conf", "qsection", "ran", "rsv_conf", "section", "uplink_fact"]
