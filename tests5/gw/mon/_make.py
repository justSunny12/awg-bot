"""Как тесты поднимают модуль `gw.mon` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора (`gw/mon/{api,model}.py`; каталог `proto/events.toml`):
- четыре операции (`state`, `hardware`, `refresh`, `repair`); такты `gw.mon.tick` (раз в `monitor_minutes`, сдвиг
  40 % периода, первый на старте, ходит в сеть, `rethink` — своя настройка) и `gw.mon.push` (`OnDemand`, `wake` —
  нижние модули области и `notify.eventq`, `identity`, `channels.telegram`); действия после доставки
  `gw.mon.streak_armed` / `gw.mon.streak_disarmed` (`Ack.eager`); реакции настроек `monitor_minutes`,
  `link_alert_loud`, `temp_alert_c` → `gw.keep.tick()`;
- соседи — по их `api.py`: `gw.host` (`probe`, `observed`, `heal`, `reassert`, `link`, `uplink`, `env`, `plumbing` —
  в нём и штамп контракта линка `contract`; секретный `link_conf` сцена отдаёт с другим штампом — чтобы чтение было
  видно),
  `gw.channel` (`snapshot_put`, `state`, `server`, `traffic`), `gw.sshaccess.follow(probe)` / `forget_static()`,
  `gw.lan.observe(probe)`, `gw.own.observe(probe)` / `tick(lan_mode)`, `gw.svc.observe(probe)` / `scan()`, `gw.cfg.tick()` / `prints(env, plumbing)`, `gw.keep.tick()`, `health` (`hardware`, `awg_module`, `alert_streak`, `boot`), `updates.installed()`,
  `identity.admin()`, `notify.eventq.waiting_count()`, `channels.telegram.adapter()`; сторона хоста —
  `host.awg_gen` (`module_built` — тег модуля); юнит обвязки для первого такта — `gw.host.unit()` (`Scene.link_unit`;
  монотонные часы сборки — `Scene.monotonic`, по умолчанию `FakeClock.monotonic`);
- порты, которые модуль исполняет: `notify.eventq.Presence` (`own`, `absent`) и `notify.mail.Egress` (`ready`).

Сборка — по докстроке `gw/mon/build.py` (на стыке правится только этот файл):
- `gw.mon.build.build(base, **соседи)`: имена аргументов — `gwhost`, `channel`, `sshaccess`, `lan`, `own`, `svc`,
  `cfg`, `keep`, `health`, `updates`, `identity`, `eventq`, `telegram` (договоры соседей), `host` (сторона
  хоста `gw.mon._host.core.Core(client)`), `dial` (шов пробы выхода наружу), `monotonic` (монотонные часы),
  `hostname` (имя машины), `spread` (сдвиг срока зонда в простое, вид `common.backoff.jitter`). Стенд передаёт только
  те из них, что названы в подписи `build` (лишние соседи не мешают; недостающий обязательный — отказ сборки);
- шов пробы выхода наружу (`Net`): соединение TCP к цели — вызов `dial(host, port, timeout_s)`; удача — возврат,
  неудача — `OSError`; миллисекунды пробы монитор меряет своими монотонными часами (стенд их не двигает — 0 мс);
  монитор не открывает сокетов сам (сеть в `tests5` закрыта — попытка соединения валит тест). К нескольким целям
  монитор ходит разом (потоками) и берёт первый ответ — `rounds()` считает пробы, а не соединения, и стенд после
  такта дожидается потоков пробы (`settle`): иначе запоздавшее соединение попало бы в счёт следующего такта;
- исполнения портов строятся над исполнителем `Api` сборки: `gw/mon/serves.py::Presence(api)`, `::Egress(api)`;
- признак «улика выхода» — счётчики линка из `gw.host.observed(probe)` (`Link.rx/tx`; ответы пользователям — `tx`,
  спрос — `rx`), собственные байты канала — `gw.channel.traffic()`;
- `gw.channel.snapshot_put` — подставным соседом `fake(gw.channel.Api)` (снимок сверяется видом значения);
- статика железа (ядра без модуля, SMART, модуль AWG) — из кэша процесса 45 минут по монотонным часам: такт через
  `STATIC_MIN` минут видит новую статику, «Статус» (`refresh`) — сразу;
- слово питания `health.Hardware.throttled` — биты прошивки платы: 0–3 «сейчас» (`under_voltage`, `freq_capped`,
  `throttled`, `soft_temp_limit` — порядок перечня `ThrottleCode`), 16–19 — то же «с загрузки»; серия питания
  плохая, когда есть недонапряжение сейчас (поле события `flags` — коды «сейчас»);
- «линк мёртв» — `Link.alive` ложно при известном рукопожатии; рукопожатие `unknown` — замера нет; выход наружу
  мёртв — ни одна цель не ответила;
- перезапуск процесса — новая сборка над той же базой, теми же часами и соседями (`restart`);
- действие после доставки получает строку очереди (`kernel.events.Row`) доставленного события: имя, вариант и поля
  — как у выпуска;
- «шаг идёт внутри транзакции» видно по глубине транзакции ядра потока (`in_tx`); «запись монитора — одна
  транзакция» — по счётчику коммитов ядра (`Kernel.commits`: подставные соседи сами не коммитят); «другой поток
  пишет в базу, пока шаг ждёт службу хоста» — второе соединение без ожидания замка (`_db.other_write`), позванное
  из ответа подставного соседа.
"""
from __future__ import annotations

import importlib
import inspect
import threading
from pathlib import Path
from typing import Any, Callable, Mapping

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import Adapter
from awgbot.agent.gw.ask import api as ask_api
from awgbot.agent.gw.cfg import api as cfg_api
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server, State, Traffic
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.host.model import (Env, Healed, Link, NamedSet, Plumbing, Probe, Reasserted, SshPort, Stale, Table,
                                        Uplink)
from awgbot.agent.gw.keep import api as keep_api
from awgbot.agent.gw.lan import api as lan_api
from awgbot.agent.gw.model import Check, Group, Note
from awgbot.agent.gw.own import api as own_api
from awgbot.agent.gw.own.model import Own
from awgbot.agent.gw.sshaccess import api as gwssh_api
from awgbot.agent.gw.svc import api as svc_api
from awgbot.agent.gw.upd import api as upd_api
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import AwgModule, Boot
from awgbot.agent.health.model import Hardware as HwRaw
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Binding, Participant
from awgbot.agent.kernel.events import Row
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import Installed
from awgbot.agent.wire.gwchan.doc import LinkConf
from awgbot.agent.wire.gwchan.wgconf import STAMP_LINE
from awgbot.agent.wire.gwchan.snapshot import CfgPrints, Snapshot
from awgbot.core.host.model import AwgGen
from awgbot.proto.errors import HostRefusal
from awgbot.proto.eventq import To
from tests5.kit import FakeClock, FakeHost, Stand, fake, stand
from tests5.kit.clock import T0
from tests5.kit.sched import ManualSched

MODULE = "gw.mon"
TICK = "gw.mon.tick"
PUSH = "gw.mon.push"
ARMED = "gw.mon.streak_armed"
DISARMED = "gw.mon.streak_disarmed"
PERIOD_MIN = 3                                   # умолчание `app.gateway.monitor_minutes`
STATIC_MIN = 46                                  # шаг такта, при котором статика железа (ядра, SMART, модуль) перечитана

LINK_PEER = "203.0.113.10"                       # адрес сервера в ядре при свежем рукопожатии
LINK_ADDR = "10.99.0.2/30"
LAN_ADDR = "192.168.50.2"
ADMIN_TG = "100200300"
BOT = 7000001                                    # номер бота шлюза
OTHER_BOT = 7000002
STEP = 1 << 20                                   # «трафик пошёл»: заведомо больше порога улики
MODULE_TAG = "awg-1.0.0-DUMMY"
HOSTNAME = "gw-DUMMY"
BOOT_ID = "0f0e0d0c-DUMMY"
CONTRACT = "2"                                   # штамп договора линка в стоящем конфиге

# соседи, которых монитор зовёт в такте, и типы, что они отдают
WAKE = frozenset({"gw.cfg", "gw.keep", "gw.join", "gw.channel", "notify.eventq", "identity",
                  "channels.telegram"})


def chk(code: str, ok: bool | None, group: Group = "", *, heal: bool = False, off: bool = False,
        note: Note | None = None) -> Check:
    return Check(code=code, ok=ok, group=group, off=off, heal=heal, note=note)          # type: ignore[arg-type]


def refusal(op: str, code: str = "failed", why: str = "exit") -> HostRefused:
    return HostRefused(HostRefusal(op=op, code=code, why=why, detail="DUMMY"))     # type: ignore[arg-type]


def in_tx(st: Stand) -> bool:
    """Идёт ли сейчас транзакция ядра в этом потоке (глубина внешней транзакции)."""
    return st.kernel.in_tx()


class Net:
    """Шов пробы выхода наружу (`dial`): по цели — соединилось или отказ соединения. Журнал — `calls`."""

    def __init__(self) -> None:
        self.ok = True
        self.answers: dict[str, object] = {}                     # по цели (истина — ответила); нет в словаре — `ok`
        self.calls: list[tuple[str, int, float]] = []
        self._lock = threading.Lock()

    def __call__(self, host: str, port: int, timeout_s: float) -> None:
        with self._lock:
            self.calls.append((host, int(port), float(timeout_s)))
        if not bool(self.answers.get(host, self.ok)):
            raise OSError(110, "DUMMY connect timed out")

    def rounds(self) -> int:
        """Сколько было проб: проба ходит к каждой цели не больше раза, повтор цели — уже следующая проба."""
        n, seen = 0, set()
        with self._lock:
            calls = list(self.calls)
        for host, _, _ in calls:
            if not seen or host in seen:
                n, seen = n + 1, set()
            seen.add(host)
        return n


def settle() -> None:
    """Дождаться потоков пробы выхода наружу: монитор берёт первый ответ и не ждёт остальных целей."""
    for t in threading.enumerate():
        if t is not threading.current_thread() and t.name.startswith("ThreadPoolExecutor"):
            t.join(timeout=10)


class Spread:
    """Сдвиг срока зонда в простое (вид `common.backoff.jitter`: срок ± 40 %): тест выбирает долю отрезка
    (`factor`: 0 — нижний край, 1 — верхний)."""

    def __init__(self, factor: float = 0.5) -> None:
        self.factor = factor
        self.calls: list[float] = []

    def __call__(self, base: float) -> float:
        self.calls.append(base)
        return base * (0.6 + 0.8 * self.factor)


class Scene:
    """Шлюз глазами монитора: обвязка, линк, соседи области, железо, адаптер Telegram, очередь, выход наружу.

    Поля ниже — обстановка; соседи отвечают по ним на каждый вызов. `journal` — все вызовы соседей по порядку:
    `(сосед, операция, аргументы)`."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.journal: list[tuple[str, str, dict[str, Any]]] = []
        self.listeners: dict[tuple[str, str], Callable[[dict[str, Any]], None]] = {}
        # линк и обвязка
        self.link_state = "alive"                    # alive | dead | unknown
        self.peer_fresh = True
        self.rx = 0
        self.tx = 0
        self.checks: tuple[Check, ...] = (chk("guard", True), chk("chains", True), chk("ip_forward", True))
        self.stale = Stale()
        self.table: Table | None = Table(present=True, chains=("input", "forward"), sets=(NamedSet("tg4", ()),),
                                         masq_ifaces=("eth0",), router_masq=(), ssh_ports=(SshPort("input", 22),),
                                         ssh_filter=False)                       # type: ignore[arg-type]
        self.mark = "confirmed"
        self.lan_addr: str | None = LAN_ADDR
        self.healed = Healed()
        self.contract: str | None = CONTRACT             # штамп договора линка в обходе gw.host; None — не узнан
        self.reasserted = Reasserted(state="done")
        # соседи области
        self.ssh_checks: tuple[Check, ...] = (chk("ssh_port", True, "ssh"),)
        self.lan_checks: tuple[Check, ...] = (chk("transit", True, "lan"),)
        self.svc_checks: tuple[Check, ...] = (chk("smb_own", True, "svc"),)
        self.own_checks: tuple[Check, ...] = (chk("own_lists", True, "own"),)
        self.prints = CfgPrints(gen=3, prints={"env": "0123456789abcdef"})
        # сервер и канал
        self.role: str | None = "active"
        self.standby: bool | None = False
        self.online = True
        self.ch_rx = 0
        self.ch_tx = 0
        self.put_answer = True                       # ответ `gw.channel.snapshot_put`: ушло ли что-то
        self.joining = False                         # `gw.channel.state().joining`: идёт сессия сопряжения
        self.state_error: BaseException | None = None    # отказ `gw.channel.state`
        # железо
        self.temp_mc: int | None = 50_000
        self.throttled: int | None = 0
        self.smart: str | None = "ok"
        self.kernels_total: int | None = 2
        self.missing: tuple[str, ...] = ()
        self.awg = AwgModule(version="1.0.20260101", srcversion="ABCDEF0123456789ABCDEF0")   # type: ignore[arg-type]
        self.streak = 2                                                          # health.alert_streak()
        # бот шлюза и очередь
        self.bot_on = True
        self.heard: str | None = "ok"                 # что бот последним сказал о Telegram (`Adapter.heard`)
        self.seen_by: str | None = f"telegram:{BOT}"
        self.waiting = 4
        # выход наружу
        self.net = Net()
        self.spread = Spread()
        self.host = FakeHost()
        self.host.answer_with("host.awg_gen", lambda: AwgGen(applied=1, target=None,             # type: ignore[arg-type]
                                                             module_built=MODULE_TAG))
        self.link_unit = "active"                        # ответ `gw.host.unit()`
        self.plumb_unit = "active"                       # юнит обвязки в обходе такта (`Plumbing.unit`)
        self.lan_mode = True                             # строки юнита: VPN-транзит включён
        self.env_read = True                             # обход прочитал строки юнита
        self.monotonic: Callable[[], float] = clock.monotonic     # монотонные часы сборки
        self._fakes()

    # ── обстановка: готовые повороты ─────────────────────────────────────────
    def link(self) -> Link:
        at = self.clock.moment()
        if self.link_state == "unknown":
            return Link(up=False, alive=False, handshake="unknown", rx=self.rx, tx=self.tx,  # type: ignore[arg-type]
                        addr=None, peer=None, month="2026-01", month_rx=0, month_tx=0, at=at)       # type: ignore[arg-type]
        alive = self.link_state == "alive"
        fresh = alive and self.peer_fresh
        return Link(up=True, alive=alive, handshake="fresh" if fresh else "stale",  # type: ignore[arg-type]
                    rx=self.rx, tx=self.tx, addr=LINK_ADDR, peer=LINK_PEER if fresh else None,              # type: ignore[arg-type]
                    month="2026-01", month_rx=self.rx, month_tx=self.tx, at=at, handshake_at=at)            # type: ignore[arg-type]

    def uplink(self) -> Uplink:
        return Uplink(iface="awg0", handshake="fresh", endpoint="vpn.example.org",              # type: ignore[arg-type]
                      endpoint_is_ip=False, device="ab12cd34", rule=True, route=True)

    def plumbing(self) -> Plumbing:
        return Plumbing(unit=self.plumb_unit, enabled=True, mark=self.mark, lan_addr=self.lan_addr,             # type: ignore[arg-type]
                        router="192.168.50.1", installed=True, contract=self.contract)  # type: ignore[arg-type]

    def env(self) -> Env:
        return Env(client_subnet="10.8.0.0/24", link_if="awg-gw", admin_ips=("10.8.0.2",),          # type: ignore[arg-type]
                   lan_mode=self.lan_mode, lan_subnets=("192.168.50.0/24",), peer_lan_nets=(),       # type: ignore[arg-type]
                   resolver="10.8.0.1", channel_port=8787)                                           # type: ignore[arg-type]

    def probe(self) -> Probe:
        """Обход такта: строки юнита — по обстановке (`env_read` ложь — обход их не прочитал)."""
        return Probe(link=self.link(), uplink=self.uplink(), table=self.table, plumbing=self.plumbing(),
                     checks=self.checks, stale=self.stale, env=self.env() if self.env_read else None, peer=None)

    def hw(self, static: bool = True) -> HwRaw:
        if not static:                                    # носитель и ядра не читаются вовсе
            return HwRaw(temp_mc=self.temp_mc, throttled=self.throttled, smart=None,            # type: ignore[arg-type]
                         kernels_total=None, kernels_missing=None, missing_names=())
        return HwRaw(temp_mc=self.temp_mc, throttled=self.throttled, smart=self.smart,          # type: ignore[arg-type]
                     kernels_total=self.kernels_total,
                     kernels_missing=None if self.kernels_total is None else len(self.missing),
                     missing_names=self.missing)                                              # type: ignore[arg-type]

    def admin(self) -> Participant:
        b = Binding(provider="telegram", subject=ADMIN_TG, label="", handle="", seen_at=None if self.seen_by is None  # type: ignore[arg-type]
                    else T0.isoformat(timespec="seconds"), seen_by=self.seen_by,                 # type: ignore[arg-type]
                    created_at=T0.isoformat(timespec="seconds"))                                # type: ignore[arg-type]
        return Participant(id=1, name="", roles=["admin"], bindings=[b], chat=b)            # type: ignore[arg-type]

    def adapter(self) -> Adapter:
        if not self.bot_on:
            return Adapter(on=False)
        return Adapter(on=True, number=BOT, handle="gw_bot", name="DUMMY gw bot", heard=self.heard)  # type: ignore[arg-type]

    # ── соседи ───────────────────────────────────────────────────────────────
    def _on(self, who: str, f: Any, op: str, fn: Callable[..., Any]) -> None:
        def run(**args: Any) -> Any:
            self.journal.append((who, op, dict(args)))
            hook = self.listeners.get((who, op))
            if hook is not None:
                hook(dict(args))
            return fn(**args)
        f.answer_with(op, run)

    def _fakes(self) -> None:
        g = self.gwhost = fake(gwhost_api.Api)
        self._on("gw.host", g, "unit", lambda: self.link_unit)
        self._on("gw.host", g, "probe", self.probe)
        self._on("gw.host", g, "observed", lambda probe: probe.link)
        self._on("gw.host", g, "heal", lambda stale: self.healed)
        self._on("gw.host", g, "reassert", lambda why, throttled=False: self.reasserted)
        self._on("gw.host", g, "link", self.link)
        self._on("gw.host", g, "uplink", self.uplink)
        self._on("gw.host", g, "plumbing", self.plumbing)
        self._on("gw.host", g, "link_conf", lambda: LinkConf(conf=STAMP_LINE.format("99") + "[Interface]\n"))
        self._on("gw.host", g, "env", self.env)
        c = self.channel = fake(channel_api.Api)
        self._on("gw.channel", c, "snapshot_put", lambda snapshot: self.put_answer)
        self._on("gw.channel", c, "state", self._state)
        self._on("gw.channel", c, "server", lambda: Server(role=self.role, carries=self.role == "active",  # type: ignore[arg-type]
                                                           standby=self.standby, slot_name="gw-one", version=None,
                                                           bot="", bot_name="", lan_virtual=()))
        self._on("gw.channel", c, "traffic", lambda: Traffic(rx=self.ch_rx, tx=self.ch_tx))   # type: ignore[arg-type]
        s = self.sshaccess = fake(gwssh_api.Api)
        self._on("gw.sshaccess", s, "follow", lambda probe: (None, self.ssh_checks))
        self._on("gw.sshaccess", s, "forget_static", lambda: None)
        ln = self.lan = fake(lan_api.Api)
        self._on("gw.lan", ln, "observe", lambda probe: (None, self.lan_checks))
        self._on("gw.lan", ln, "state", lambda: None)
        o = self.own = fake(own_api.Api)
        own = Own(vpn=0, ru=0, active=False, sync="off", pending=0, broken="", detail="", rejected=())
        self._on("gw.own", o, "observe", lambda probe: (own, self.own_checks))
        self._on("gw.own", o, "state", lambda: own)
        self._on("gw.own", o, "tick", lambda lan_mode: None)
        v = self.svc = fake(svc_api.Api)
        self._on("gw.svc", v, "observe", lambda probe: (None, self.svc_checks))
        self._on("gw.svc", v, "scan", lambda: True)
        self._on("gw.svc", v, "state", lambda: None)
        f = self.cfg = fake(cfg_api.Api)
        self._on("gw.cfg", f, "tick", lambda: None)
        self._on("gw.cfg", f, "prints", lambda env, plumbing: self.prints)
        k = self.keep = fake(keep_api.Api)
        self._on("gw.keep", k, "tick", lambda: None)
        self.upd = fake(upd_api.Api)
        a = self.ask = fake(ask_api.Api)
        self._on("gw.ask", a, "questions", lambda: [])
        h = self.health = fake(health_api.Api)
        self._on("health", h, "hardware", self.hw)
        self._on("health", h, "awg_module", lambda: self.awg)
        self._on("health", h, "alert_streak", lambda: self.streak)
        self._on("health", h, "boot",
                 lambda: Boot(id=BOOT_ID, at=T0.isoformat(timespec="seconds")))   # type: ignore[arg-type]
        u = self.updates = fake(updates_api.Api)
        self._on("updates", u, "installed", lambda: Installed(version="4.9.0", digest="", release_build=False,  # type: ignore[arg-type]
                                                              generation=1))                              # type: ignore[arg-type]
        i = self.identity = fake(identity_api.Api)
        self._on("identity", i, "admin", self.admin)
        q = self.eventq = fake(eventq_api.Api)
        self._on("notify.eventq", q, "waiting_count", lambda: self.waiting)
        t = self.telegram = fake(telegram_api.Api)
        self._on("channels.telegram", t, "adapter", self.adapter)
        self._on("channels.telegram", t, "adapter_up", lambda: None)

    # ── журнал ───────────────────────────────────────────────────────────────
    def ops(self, *who: str) -> list[str]:
        """Вызовы соседей по порядку — «сосед.операция»; `who` — только этих соседей."""
        return [f"{w}.{op}" for w, op, _ in self.journal if not who or w in who]

    def args_of(self, who: str, op: str) -> list[dict[str, Any]]:
        return [a for w, o, a in self.journal if (w, o) == (who, op)]

    def _state(self) -> State:
        if self.state_error is not None:
            raise self.state_error
        return State(online=self.online, since=None, joining=self.joining, need=None, need_here=False)

    def snapshots(self) -> list[Snapshot]:
        """Снимки, отданные каналу (`gw.channel.snapshot_put`), по порядку."""
        return [a["snapshot"] for a in self.args_of("gw.channel", "snapshot_put")]

    def clear(self) -> None:
        self.journal.clear()
        self.net.calls.clear()


def _deps(scene: Scene, params: Mapping[str, inspect.Parameter]) -> dict[str, Any]:
    known: dict[str, Callable[[], Any]] = {
        "gwhost": lambda: scene.gwhost, "channel": lambda: scene.channel, "sshaccess": lambda: scene.sshaccess,
        "lan": lambda: scene.lan, "own": lambda: scene.own, "svc": lambda: scene.svc,
        "cfg": lambda: scene.cfg, "keep": lambda: scene.keep,
        "upd": lambda: scene.upd, "ask": lambda: scene.ask, "health": lambda: scene.health,
        "updates": lambda: scene.updates, "identity": lambda: scene.identity, "eventq": lambda: scene.eventq,
        "telegram": lambda: scene.telegram, "dial": lambda: scene.net, "monotonic": lambda: scene.monotonic,
        "hostname": lambda: (lambda: HOSTNAME), "spread": lambda: scene.spread,
        "host": lambda: importlib.import_module("awgbot.agent.gw.mon._host.core").Core(scene.host),
    }
    return {name: make() for name, make in known.items() if name in params}


def _build() -> Callable[..., Any]:
    return importlib.import_module("awgbot.agent.gw.mon.build").build          # type: ignore[no-any-return]


def mon_stand(tmp_path: str | Path, scene: Scene | None = None, *, settings: dict[str, object] | None = None,
              clock: FakeClock | None = None, monotonic: Callable[[], float] | None = None) -> tuple[Stand, Scene]:
    """Модуль `gw.mon` своей сборкой над `Scene` (роль шлюза); `monotonic` — свои монотонные часы сборки (и её
    перезапусков), отдельно от стенных."""
    clock = clock or (scene.clock if scene is not None else FakeClock())
    scene = scene or Scene(clock)
    if monotonic is not None:
        scene.monotonic = monotonic
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    build = _build()
    deps = _deps(scene, inspect.signature(build).parameters)
    st = stand(build, MODULE, tmp_path, role="gateway", clock=clock, settings=settings, **deps)
    return st, scene


def restart(st: Stand, scene: Scene) -> Stand:
    """Перезапуск процесса глазами модуля: новая сборка над той же базой, часами, настройками и соседями."""
    build = _build()
    made = build(st.base, **_deps(scene, inspect.signature(build).parameters))
    own = made[0] if isinstance(made, tuple) else made
    sched = ManualSched(MODULE, role="gateway", order=st.sched.order)
    sched.add_all(own.jobs)
    st.kernel.on_commit(sched.committed)
    return Stand(own, tuple(made[1:]) if isinstance(made, tuple) else (), st.base, st.kernel, st.clock, st.events,
                 st.conf, sched, st.definition)


def tick(st: Stand, scene: Scene, minutes: float = PERIOD_MIN) -> Any:
    """Такт монитора через период: часы вперёд, затем такт (и потоки его пробы выхода наружу — до конца)."""
    scene.clock.shift(minutes=minutes)
    try:
        return st.tick(TICK)
    finally:
        settle()


def ticks(st: Stand, scene: Scene, n: int, minutes: float = PERIOD_MIN) -> None:
    for _ in range(n):
        tick(st, scene, minutes)


def warm(st: Stand, scene: Scene) -> None:
    """Первый такт процесса при здоровом шлюзе; события и журнал — прочь."""
    tick(st, scene)
    st.events.clear()
    scene.clear()


def row(kind: str, variant: str = "", fields: Mapping[str, object] | None = None) -> Row:
    """Строка очереди доставленного события — аргумент действия «после доставки»."""
    return Row(seq=1, eid=1, at=T0.isoformat(timespec="seconds"), kind=kind, variant=variant, to=To("admin"),
               urgency="critical", fields=dict(fields or {}))


def ack(st: Stand, name: str, kind: str, variant: str = "", fields: Mapping[str, object] | None = None) -> None:
    """Исполнить действие «после доставки» `name` над доставленным событием."""
    st.built.acks[name].run(row(kind, variant, fields))


def presence(st: Stand) -> Any:
    """Исполнение порта `notify.eventq.Presence` этой сборкой."""
    return importlib.import_module("awgbot.agent.gw.mon.serves").Presence(st.api)


def egress_port(st: Stand) -> Any:
    """Исполнение порта `notify.mail.Egress` этой сборкой."""
    return importlib.import_module("awgbot.agent.gw.mon.serves").Egress(st.api)


def job(st: Stand, name: str) -> Any:
    found = [j for j in st.built.jobs if j.name == name]
    assert found, f"такта {name!r} нет среди {[j.name for j in st.built.jobs]}"
    return found[0]


def check(checks: tuple[Check, ...], code: str) -> Check:
    found = [c for c in checks if c.code == code]
    assert found, f"проверки {code!r} нет среди {[c.code for c in checks]}"
    return found[0]


def codes(checks: tuple[Check, ...]) -> list[str]:
    return [c.code for c in checks]


__all__ = ["ADMIN_TG", "ARMED", "BOOT_ID", "BOT", "CONTRACT", "DISARMED", "HOSTNAME", "LAN_ADDR", "LINK_PEER", "MODULE",
           "MODULE_TAG", "Net", "OTHER_BOT", "PERIOD_MIN", "PUSH", "STATIC_MIN", "STEP", "Scene", "Spread", "TICK", "WAKE", "ack",
           "check", "chk", "codes", "egress_port", "in_tx", "job", "mon_stand", "presence", "refusal", "restart", "row",
           "settle", "tick", "ticks", "warm"]
