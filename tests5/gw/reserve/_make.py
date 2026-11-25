"""Как тесты поднимают модуль `gw.reserve` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора: `gw/reserve/api.py` (8 операций; такты `gw.reserve.tick` и `gw.reserve.quorum`, долгие задачи
`gw.reserve.guest` и `gw.reserve.probes`), `gw/reserve/model.py` (типы, сроки, три настройки); соседи — `gw.host.api.Api`
(`uplink_follow`, `uplink`, `uplink_peer`, `link`, `link_peer`, `link_peer_put`, `env`), `gw.channel.api.Api`
(`send`, `state`), порт `gw.channel.api.Part` (исполняет модуль), `channels.telegram.api.Api` (`networks`,
`adapter`); служба хоста — `core.link` (`gw_rsv_*`), `core.zone` (`quo_*`), `core.net.socket`; провод —
`wire/pair/guest.py`, `wire/quorum/**`, `wire/gwchan/{doc,prints,check_conf}.py`; алгоритм — `agent/quorum` (`Timing()`).

Сборка — по докстроке `gw/reserve/build.py`:
- `build(base, *, host, gwhost, channel, telegram, dns, net, monotonic, spread) -> Built[Api]`; сторона хоста —
  `gw.reserve._host.Core(client)` над подставной службой хоста;
- исполнение порта `gw.channel.Part` — `gw/reserve/serves.py::Part(api)` над исполнителем `Api` модуля;
- `monotonic` — монотонные часы над `FakeClock` со сдвигом `MONO0` (настоящие монотонные часы не начинаются с нуля, а
  правило голосующего считает момент 0 «отметки нет»); `spread(нижняя, верхняя)` — разброс (тест даёт середину);
- `dns` — запись у авторитетного сервера (`addrs(name)`; не прочиталась — `OSError`): `_scene.Auth`;
- `net` — один шов сети (`_scene.Net`): `probe(addr)` — сокет зонда (дескриптор берёт у службы хоста
  `net.socket(quo_probe, addr)`, как исполнение по умолчанию; отказ службы хоста — как есть), `wait(socks, срок)` —
  ждёт событие (ответ теста, новый сокет, остановку задач), а не часы; `dial(host, port, срок)` — соединение
  гостевого канала поверх пары сокетов (второй конец — подставному резерву), поток строк — `_net.SockStream` тела;
  `uplink_dns(iface, resolver, срок)` — ответы теста по порядку; `resolve4(host, срок)` — адрес вместо имени;
- сокеты зондов открывает такт голосующего после подъёма интерфейсов зондов, задача `gw.reserve.probes` их читает;
- рукопожатие гостевого канала — по договору провода (`wire/pair/guest.py`, `wire/_shape.ENVELOPE`): нонс стороны —
  поле `nonce` конверта в её первом слове (`hello` шлюза подписан без нонса; первое слово резерва — `state`, `addr`
  или `need_release` — подписано нонсом шлюза); дальше подпись — нонсом получателя; `seq` подставного резерва растёт
  с 1;
- «пользователи у резерва» по записи — запись называет адрес резерва (хост `Endpoint` линка к резерву), а не основы;
- перезапуск агента — новая сборка над той же базой (`Rig.restart`);
- оборот задачи `gw.reserve.probes` — метод `turn()` объекта, чей `run` объявлен задачей (`Rig.turn`): тест сроков
  зовёт его сам под подставными часами, ожидание стенда при этом не ждёт (`Net.instant`), а срок, переданный
  ожиданию, записан (`Net.waits`);
- `Kernel.to_disk` ядра стенда обёрнут счётчиком (`Rig.disk_calls`, `Rig.on_disk`); запись голосующего тест читает
  хранилищем модуля над тем же ядром (`Rig.votes`);
- раздел `quorum` стенда несёт цифры лидера по умолчанию (`Timing().digits()`): без цифр шлюз не голосует.
"""
from __future__ import annotations

import base64
import contextlib
import threading
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable, Iterator

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import Adapter, Networks
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import State
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.host.model import UPLINK_STALE_S, Env, Followed, Link, LinkPeer, Uplink, UplinkPeer
from awgbot.agent.gw.reserve import _host as reserve_host
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.wiring import Base
from awgbot.agent.quorum.model import Timing
from awgbot.agent.wire.gwchan.check_conf import check_quorum, check_reserve
from awgbot.agent.wire.gwchan.doc import LinkConf, QuorumPoint, QuorumSection, ReserveSection
from tests5.kit import FakeClock, Stand, fake, stand
from tests5.kit.conf import DictConf
from tests5.kit.db import module_def
from tests5.kit.events import EventLog
from tests5.kit.sched import ManualSched
from tests5.kit.stand import _order

from ._peer import WAIT_S, Dgram, Reserve
from ._scene import Auth, HostScene, Net, ran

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
ZONE_NETS = (f"{ZONE_SIDE}/32", "10.66.0.0/24")   # AllowedIPs линка к резерву: сторона зоны /32 первой (так пишет сервер)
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
MONO0 = 10_000.0                         # начало монотонных часов модуля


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
    """Раздел `reserve`, прошедший проверку формы (как его отдаёт `gw.cfg`): `self` — адрес своего сервера, `name` —
    его имя, `peer_host` и `peer_name` — адрес и имя второго сервера."""
    conf = over.pop("conf", None) or rsv_conf()
    base = ReserveSection(self=PRIMARY_IP, state="idle", move=0, name=NAME, slot=SLOT, record=RECORD,
                          peer_host=RSV_IP, chan=CHAN, tg=True, peer_name=PEER, link=LinkConf(conf=conf))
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
    """Раздел `quorum`, прошедший проверку формы: линия `a`, узел шлюза `a3`, зонд к серверу и (по желанию) к клону;
    `timing` не назван — цифры лидера по умолчанию, пустой словарь — раздел без цифр."""
    probes = {"h": probe_conf(H_ADDR, H_RESP, PRIMARY_IP)}
    if clone:
        probes["r"] = probe_conf(R_ADDR, R_RESP, RSV_IP)
    pt = QuorumPoint(x=3, y=y, q_gen=q_gen, qf=QF) if point else QuorumPoint(x=0, y="", q_gen=0, qf="")
    return check_quorum(QuorumSection(l=LINE, g=g, members=members, t=2, port=QPORT, e=e, probes=probes,  # type: ignore[arg-type]
                                      point=pt, timing=dict(Timing().digits().to_dict() if timing is None else timing)))


# ── соседи ────────────────────────────────────────────────────────────────────
def link_fact(*, fresh: bool = True, peer: str | None = PRIMARY_IP, at: str = "2026-01-15T12:00:00+03:00") -> Link:
    return Link(up=True, alive=fresh, handshake="fresh" if fresh else "stale", age=20 if fresh else 900,  # type: ignore[arg-type]
                rx=10_000, tx=5_000, addr=f"{GW_SIDE}/30", peer=peer if fresh else None, month="2026-01",   # type: ignore[arg-type]
                month_rx=10_000, month_tx=5_000, at=at)                                                       # type: ignore[arg-type]


def uplink_fact(*, age: int = 20, endpoint: str = "wg.example.org", is_ip: bool = False) -> Uplink:
    return Uplink(iface="awgup", handshake="fresh" if age < 180 else "stale", age=age, endpoint=endpoint,  # type: ignore[arg-type]
                  endpoint_is_ip=is_ip, device="ab12cd34", rule=True, route=True)


def uplink_peer_fact(*, age: int | None = 20, iface: str = "awgup", handshake: str = "") -> UplinkPeer:
    """Рукопожатие аплинка живьём (`gw.host.uplink_peer`): свежее — не старше `UPLINK_STALE_S`."""
    hs = handshake or ("never" if age is None else "fresh" if age <= UPLINK_STALE_S else "stale")
    return UplinkPeer(iface=iface, handshake=hs, age=age)                                  # type: ignore[arg-type]


def env_fact() -> Env:
    return Env(client_subnet="10.8.0.0/24", link_if="awglink", admin_ips=("10.8.0.2",), lan_mode=False,   # type: ignore[arg-type]
               lan_subnets=(), peer_lan_nets=(), resolver="10.8.0.1", channel_port=8787)                  # type: ignore[arg-type]


def neighbours(clock: FakeClock) -> tuple[Any, Any, Any]:
    """Соседи по умолчанию: линк до своего сервера свежий (пир линка в ядре — с рукопожатием «сейчас»), аплинк жив."""
    gw = fake(gwhost_api.Api)
    gw.answer("link", link_fact())
    gw.answer("uplink", uplink_fact())
    gw.answer("uplink_peer", uplink_peer_fact())
    gw.answer("env", env_fact())
    gw.answer("uplink_conf", None)
    gw.answer_with("link_peer", lambda: LinkPeer(pub=PUB, addr=PRIMARY_IP, port=51820,                # type: ignore[arg-type]
                                                 handshake=clock.now().isoformat(timespec="seconds"),   # type: ignore[arg-type]
                                                 alive=True))
    gw.answer("link_peer_put", True)
    gw.answer("uplink_follow", Followed(state="same"))
    ch = fake(channel_api.Api)
    ch.answer("send", True)
    ch.answer("state", State(online=True, since=None, joining=False, need=None, need_here=False))
    tg = fake(telegram_api.Api)
    tg.answer("networks", Networks(core=(), learned=(), out=TG_OUT))       # type: ignore[arg-type]
    tg.answer("adapter", Adapter(on=True, number=1, handle="gw_bot", name="Gw"))
    return gw, ch, tg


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
        self._jumped = 0.0                       # на столько часы хоста ушли вперёд мимо монотонных
        self.net = Net()
        self.auth = Auth((PRIMARY_IP,))
        self.scene = HostScene(self.net)
        self.host = self.scene.host
        self.net.host = self.host
        self.gw, self.channel, self.telegram = neighbours(self.clock)
        self._threads: list[tuple[threading.Thread, threading.Event]] = []
        self.reserves: list[Reserve] = []
        self.disk_calls = 0                      # сколько раз модуль звал `Kernel.to_disk`
        self.on_disk: Callable[[], None] | None = None   # что тест смотрит в этот миг (исключение — отказ диска)
        self.st: Stand = self._build(fresh=True)
        self._wrap_disk()

    # ── сборка ───────────────────────────────────────────────────────────────
    def _deps(self) -> dict[str, Any]:
        return dict(host=reserve_host.Core(self.host), gwhost=self.gw, channel=self.channel, telegram=self.telegram,
                    dns=self.auth, net=self.net, monotonic=self.mono, spread=_spread)

    def mono(self) -> float:
        return MONO0 + self.clock.monotonic() - self._jumped

    def jump_host_clock(self, *, seconds: float) -> None:
        """Часы хоста прыгнули (вперёд или назад), монотонные — нет."""
        if seconds >= 0:
            self.clock.shift(seconds=seconds)
        else:
            self.clock._now = self.clock._now + timedelta(seconds=seconds)   # `shift` назад не ходит, а часы хоста — да
        self._jumped += seconds

    def _wrap_disk(self) -> None:
        kernel = self.st.kernel
        real = kernel.to_disk

        def to_disk() -> None:
            self.disk_calls += 1
            if self.on_disk is not None:
                self.on_disk()
            real()
        kernel.to_disk = to_disk                                     # type: ignore[method-assign]

    def votes(self) -> Any:
        """Запись голосующего (`votes`) — хранилищем модуля над ядром стенда."""
        from awgbot.agent.gw.reserve.store import Store
        return Store(self.st.kernel).votes()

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
        self._wrap_disk()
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

    def turn(self, seconds: float = 0) -> float:
        """Один оборот задачи зондов в потоке теста под подставными часами (ожидание → ответы → сроки): ожидание
        стенда не ждёт, ответы — уже поданные (`Dgram.feed`). Ответ — срок, который оборот передал ожиданию."""
        self.net.instant = True
        if seconds:
            self.clock.shift(seconds=seconds)
        self._task("gw.reserve.probes").run.__self__.turn()
        return self.net.waits[-1]

    def put(self, sec: ReserveSection | None = None, **over: Any) -> Any:
        return self.api.section_put(sec if sec is not None else section(**over))

    def qput(self, sec: QuorumSection | None = None, *, pair: bool = True, **over: Any) -> Any:
        """Раздел `quorum`. Узел шлюза — линия раздела и слот из раздела `reserve`: без него голоса нет, поэтому
        стенд ставит раздел `reserve` первым, если его ещё нет (`pair=False` — не ставить)."""
        if pair and self.api.link() is None:
            self.put()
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
        self.net.shutdown()
        for d in self.net.dgrams.values():
            d.close()
        for s in self.net.ends:
            with contextlib.suppress(OSError):
                s.close()
        for th, _ in self._threads:
            th.join(WAIT_S)
            assert not th.is_alive(), f"долгая задача {th.name} пережила остановку"
        self._threads.clear()
        self.net.down = False

    def guest(self, *, hello: bool = True) -> Reserve:
        """Поднять задачу гостевого канала и принять её соединение подставным резервом."""
        count = len(self.net.dials) + 1
        if not any(t.name == "gw.reserve.guest" and t.is_alive() for t, _ in self._threads):
            self.start_task("gw.reserve.guest")
        end = self.net.wait_dial(count)
        assert end is not None, "звонок гостевого канала отказан"
        rsv = Reserve(end, PSK, nonce_field=HANDSHAKE["nonce_field"], now=lambda: self.clock.now().timestamp())
        self.reserves.append(rsv)
        if hello:
            rsv.accept_hello()
        return rsv

    def probes(self) -> None:
        """Поднять задачу сокетов зондов и дождаться, что её читатель встал."""
        self.start_task("gw.reserve.probes")

    def dgram(self, addr: str = H_ADDR) -> Dgram:
        """Сокет зонда со своим адресом `addr`, который читает задача зондов. Сокеты открывает такт голосующего:
        сокета ещё нет — один такт без сдвига часов."""
        if not [d for d in self.net.by_addr(addr) if not d.closed]:
            self.qtick()
        got = [d for d in self.net.by_addr(addr) if not d.closed]
        assert got, f"сокет зонда с адресом {addr} не открыт тактом голосующего"
        assert self.net.instant or got[-1].wait_reader(), f"задача зондов не читает сокет {addr}"
        return got[-1]

    @contextlib.contextmanager
    def running(self) -> Iterator["Rig"]:
        try:
            yield self
        finally:
            self.stop_tasks()


__all__ = ["CHAN", "E", "G", "GW_SIDE", "H_ADDR", "H_RESP", "HostScene", "LINE", "MODULE", "NAME", "NEW_IP",
           "NODE", "Net", "PEER", "POINT_Y", "PRIMARY_IP", "PSK", "PSK2", "QF", "QPORT", "RECORD", "RSV_IP",
           "R_ADDR", "R_RESP", "Rig", "SLOT", "TG_OUT", "ZONE_NETS", "ZONE_SIDE", "env_fact", "link_fact",
           "Auth", "neighbours", "probe_conf", "qsection", "ran", "rsv_conf", "section", "uplink_fact",
           "uplink_peer_fact"]
