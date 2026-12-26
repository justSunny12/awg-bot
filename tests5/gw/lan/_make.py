"""Как тесты поднимают модуль `gw.lan` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора (`gw/lan/{api,model}.py`):
- четыре операции (`state`, `router`, `lists_refresh`, `observe`); такт `gw.lan.lists` (раз в `LISTS_EVERY_S`, сдвиг
  40 %, ходит в сеть); пока фиды возит канал (сессия жива, фиды приходили не раньше `FEEDS_FRESH_S`), такт никуда
  не ходит; `FAILS_TO_TELL` провалов подряд — `evt_gateway_transit_lists_failed` (`reason` — код `RefreshWhy`, `os`);
- часть канала (`gw.channel.Part`): слова `lists`, `lists_part`, `lists_ok`, ответ `lists_ack` (причина —
  `wire.gwchan.reasons.ListsWhy`), поле `hello.lists_hash`; фиды кладёт служба хоста (`lan.feed_put`) после сверки
  отпечатка (`wire.gwchan.link.feeds_hash`) и потолков размера;
- нужды: `gw.host.reassert(throttled)`, `env()`, `plumbing()`; `gw.channel` (`state`, `send`, `retry_*`); сторона
  хоста — `lan.lists_*`, `lan.feed_put`, `fw.gw_lan_table`, `iface.addrs_all`, `dns.upstreams`,
  `dns.query_local`, `lan.resolver_bind` (привязка своего резолвера), `job.wait`.

Сборка — по докстроке `gw/lan/build.py`:
- `build(base, *, host, gwhost, channel) -> Built`; `gwhost` — `gw.host.api.Api`, `channel` — `gw.channel.api.Api`;
- сторона хоста — `gw.lan._host.core.Core(host_client, monotonic=…)` (монотонные часы стенда — срок ожидания
  задания); что обвязка записала о локальной сети (интерфейс, отказ раздела) — `probe.plumbing` того же такта
  (`Plumbing.lan_if`, `lan_fail`), своего чтения `link.gw_state` у модуля нет (подставная служба хоста его не знает);
- часть канала — `gw/lan/serves.py::Part(lan_api)`; слово разбирается в обработчике сразу (синхронно); обработчику
  отдаётся тело, как его разобрал словарь (`kinds.parse("server", …).body`);
- ответ `lists_ack` уходит `channel.send` или `channel.queue` — тест принимает оба пути;
- «фиды приходили каналом» — применённое из канала `lists` (`lists_part`); `lists_ok` того же отпечатка — контакт и
  подтверждение сервера, но не применение;
- своя задача списков — `lan.lists_refresh(from_feed=False)` (помощник качает сам), фиды канала —
  `lan.lists_refresh(from_feed=True)` после `lan.feed_put`;
- `Transit.updated_at` — позднее из `lists_state().updated_at` и момента, когда сервер подтвердил фиды.

Ручки сцены: счётчики пакетов с роутера растут `packets(lan, dns)` и стоят, пока их не трогают (время — часы стенда);
состояние юнита своего резолвера — `resolver`, адреса, которые он держит, — `resolver_own` (по умолчанию 127.0.0.1 и
все `lan_addrs`, как у `bind-dynamic`), чужие слушатели порта 53 — `foreign` (ответ `lan.resolver_bind`), адреса
интерфейса — `lan_addrs`; цепочки таблицы `awg_lan` — `lan_chains`; списки по умолчанию не
пусты (`lists_state`).
"""
from __future__ import annotations

import base64
import importlib
import json
import os
import zlib
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server, State
from awgbot.agent.gw.host import api as gw_host_api
from awgbot.agent.gw.host.model import Env, Link, Plumbing, Probe, Reasserted, Stale, Uplink
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.link import feeds_hash
from awgbot.core.dns.model import Upstream
from awgbot.core.fw.model import GwCount, GwLanTable
from awgbot.core.iface.model import LinkAddrs
from awgbot.core.job.model import Job, Started
from awgbot.core.lan.model import Listener, ListsState, ResolverBind
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError, HostRefusal
from tests5.kit import FakeClock, FakeHost, Stand, fake, stand

JOB = "0123456789abcdef"
LAN4 = "192.168.50.0/24"
LAN_ADDR = "192.168.50.2"
LAN_IF = "eth0"
RESOLVER = "10.8.0.1"
DOMAINS = "a.example.org\nb.example.org\n"
NETS = "198.51.100.0/24\n203.0.113.0/24\n"


def refusal(op: str, code: str = "failed", why: str = "exit") -> HostRefused:
    return HostRefused(HostRefusal(op=op, code=code, why=why, detail="DUMMY"))     # type: ignore[arg-type]


def zblob(domains: str = DOMAINS, nets: str = NETS) -> str:
    return base64.b64encode(zlib.compress(json.dumps({"domains": domains, "nets": nets}).encode())).decode()


def lists_word(domains: str = DOMAINS, nets: str = NETS, *, hash_: str | None = None) -> Mapping[str, Any]:
    """Тело слова `lists`, как его разобрал словарь."""
    body = {"t": "lists", "hash": hash_ or feeds_hash(domains, nets), "z": zblob(domains, nets)}
    return kinds.parse("server", body).body


def server_word(kind: str, body: Mapping[str, Any]) -> Mapping[str, Any]:
    return kinds.parse("server", {"t": kind, **body}).body                       # type: ignore[arg-type]


def moment(at: datetime) -> str:
    from awgbot.agent.kernel.clock import STORE_TZ
    return at.astimezone(STORE_TZ).isoformat(timespec="seconds")


def at_of(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


class Scene:
    """Хост шлюза для VPN-транзита: помощник списков, каталог фидов, резолвер, таблица `awg_lan`; канал и обвязка."""

    def __init__(self, clock: FakeClock, *, lan_mode: bool = True, online: bool = True) -> None:
        self.clock = clock
        self.host = FakeHost()
        self.lan_mode = lan_mode
        self.online = online
        self.feeds: dict[str, bytes] = {}
        self.lists_runs: list[bool] = []                    # from_feed каждого задания списков
        self.lists_end: tuple[str, str | None] = ("ok", None)
        # списки на месте (по одной строке на запись фидов `DOMAINS`, `NETS`): пустые — проверка `lists` красная,
        # и стенд по умолчанию не должен держать её такой в каждом тесте
        self.lists_state = ListsState(updated_at=None, domains=2, nets=2, ok=True, source=None, own_vpn=0,
                                      own_ru=0, own_sync=True, lists_helper=True)
        self.upstreams: tuple[Upstream, ...] = (Upstream(addr="10.9.1.1", port=53, sent=0, failed=0),)  # type: ignore[arg-type]
        self.lan_pkts = 0                                   # счётчик заворота с роутера (`GwLanTable.lan_pkts`)
        self.dns_pkts = 0                                   # счётчик DNS с роутера (`GwLanTable.dns_pkts`)
        self.resolver = "active"                            # юнит своего резолвера (`lan.resolver_bind`)
        self.resolver_own: tuple[str, ...] | None = None    # адреса, которые он держит; None — 127.0.0.1 и `lan_addrs`
        self.foreign: tuple[Listener, ...] = ()             # чужие слушатели порта 53
        self.resolver_up_s: int | None = None               # сколько секунд юнит запущен; None — не узнать
        self.lan_chains: tuple[str, ...] = ("prerouting", "forward")    # цепочки таблицы `awg_lan`, когда она есть
        self.addr_on = LAN_IF                                # интерфейс, на котором сейчас адрес шлюза в локальной сети
        self.lan_addrs: tuple[str, ...] = (LAN_ADDR + "/24",)  # адреса на нём (пусто — адрес ещё не пришёл)
        self.lan_table = True                               # таблица `awg_lan` на месте
        self.fail: dict[str, HostRefused] = {}
        self.journal: list[tuple[str, dict[str, Any]]] = []
        self.in_tx: Callable[[], bool] | None = None        # «идёт ли транзакция базы» — тест ставит над стендом
        self.under_tx: list[str] = []                       # вызовы службы хоста, сделанные внутри транзакции
        h = self.host
        for op, fn in {
            "lan.lists_refresh": self._refresh,
            "job.wait": self._wait,
            "lan.lists_state": lambda: self.lists_state,
            "lan.feed_put": self._feed_put,
            "fw.gw_lan_table": lambda: GwLanTable(present=self.lan_table, sets=(GwCount(name="lan_dst4", count=2),),
                                                  chains=self.lan_chains if self.lan_table else (),
                                                  lan_pkts=self.lan_pkts, dns_pkts=self.dns_pkts),
            "iface.addrs_all": lambda: (LinkAddrs(name=self.addr_on, addrs=self.lan_addrs),),   # type: ignore[arg-type]
            "dns.upstreams": lambda: self.upstreams,
            "dns.query_local": lambda name, qtype, qclass: ("198.51.100.7",),
            "lan.resolver_bind": lambda: self._bind(),
        }.items():
            h.answer_with(op, self._logged(op, fn))
        self.gw_host = fake(gw_host_api.Api)
        g = self.gw_host
        g.answer_with("env", self._env)
        g.answer_with("plumbing", lambda: Plumbing(unit="active", enabled=True, mark="confirmed",       # type: ignore[arg-type]
                                                   lan_addr=LAN_ADDR, router="192.168.50.1",          # type: ignore[arg-type]
                                                   installed=True))
        g.answer_with("reassert", lambda why, throttled=False: Reasserted(state="done"))
        self.channel = fake(channel_api.Api)
        c = self.channel
        c.answer_with("state", lambda: State(online=self.online, since=None, joining=False, need=None,
                                             need_here=False))
        c.answer_with("server", lambda: Server(role="active", standby=True, slot_name="gw-one",
                                               version=None, lan_virtual=()))
        c.answer_with("send", lambda kind, body: self.online)
        c.answer_with("queue", lambda kind, body: None)
        c.answer_with("retry_note", lambda delivery, broken: None)
        c.answer_with("retry_due", lambda delivery: False)

    # ── обстановка ───────────────────────────────────────────────────────────
    def _logged(self, op: str, fn: Callable[..., Any]) -> Callable[..., Any]:
        def run(**args: Any) -> Any:
            self.journal.append((op, dict(args)))
            if self.in_tx is not None and self.in_tx():
                self.under_tx.append(op)
            err = self.fail.get(op)
            if err is not None:
                raise err
            return fn(**args)
        return run

    def refuse(self, op: str, code: str = "failed", why: str = "exit") -> None:
        self.fail[op] = refusal(op, code, why)

    def allow(self, op: str) -> None:
        self.fail.pop(op, None)

    def _env(self) -> Env:
        return Env(client_subnet="10.8.0.0/24", link_if="awg-gw", admin_ips=("10.8.0.2",),       # type: ignore[arg-type]
                   lan_mode=self.lan_mode, lan_subnets=(LAN4,) if self.lan_mode else (),           # type: ignore[arg-type]
                   peer_lan_nets=(), resolver=RESOLVER if self.lan_mode else None,                   # type: ignore[arg-type]
                   channel_port=8787)                                                                # type: ignore[arg-type]

    def _bind(self) -> ResolverBind:
        own = self.resolver_own if self.resolver_own is not None else \
            ("127.0.0.1", *(a.split("/", 1)[0] for a in self.lan_addrs))
        return ResolverBind(active=self.resolver == "active" if self.resolver else None,
                            own=tuple(own) if self.resolver == "active" else (), foreign=self.foreign,  # type: ignore[arg-type]
                            up_s=self.resolver_up_s if self.resolver == "active" else None)

    def _refresh(self, from_feed: bool) -> Started:
        self.lists_runs.append(from_feed)
        return Started(job=JOB)                                                     # type: ignore[arg-type]

    def _wait(self, id: str, seconds: int) -> Job:
        end, why = self.lists_end
        ran = Ran(end=end, how="done" if end == "ok" else None, why=why,               # type: ignore[arg-type]
                  text="" if end == "ok" else "DUMMY helper said no")
        return Job(id=id, kind="lanlists", ran=ran)                                 # type: ignore[arg-type]

    def _feed_put(self, name: str, data: int) -> None:
        chunks: list[bytes] = []
        offset = 0
        while True:
            piece = os.pread(data, 1 << 20, offset)
            if not piece:
                break
            chunks.append(piece)
            offset += len(piece)
        self.feeds[name] = b"".join(chunks)

    def packets(self, lan: int = 0, dns: int = 0) -> None:
        """С роутера пришло ещё `lan` пакетов заворота и `dns` запросов DNS (счётчики таблицы растут)."""
        self.lan_pkts += lan
        self.dns_pkts += dns

    def stats(self, sent: int, failed: int) -> None:
        self.upstreams = (Upstream(addr="10.9.1.1", port=53, sent=sent, failed=failed),)   # type: ignore[arg-type]

    # ── журнал ───────────────────────────────────────────────────────────────
    def ops(self) -> list[str]:
        return [op for op, _ in self.journal]

    def said(self, kind: str) -> list[Mapping[str, Any]]:
        """Тела слов `kind`, ушедших серверу (`send` или `queue`), — разобранные словарём стороны шлюза."""
        out: list[Mapping[str, Any]] = []
        for call in self.channel.calls:
            if call.op in ("send", "queue") and call.args["kind"] == kind:
                out.append(kinds.parse("gateway", {"t": kind, **dict(call.args["body"])}).body)
        return out


def probe(scene: Scene | None = None, *, lan_if: str | None = LAN_IF, lan_fail: str | None = "",
          holder: tuple[str, str | None] | None = None) -> Probe:
    """Живой обход обвязки одного такта (для `observe`): поля, которые `gw.lan` читает, — согласованы со `Scene`;
    итог прогона обвязки о локальной сети — `lan_if`, `lan_fail` (оба `None` — итог не прочитан); строки юнита — то,
    что сейчас отвечает подставной `gw.host.env` сцены (отказ — обход их не прочитал, `None`), без сцены — сцены по
    умолчанию (VPN-транзит включён)."""
    env: Env | None
    if scene is None:
        env = Scene(FakeClock())._env()
    else:
        try:
            env = scene.gw_host.env()
        except (HostRefused, ApiError):
            env = None
    link = Link(up=True, alive=True, handshake="fresh", rx=0, tx=0, addr="10.99.0.2/30",       # type: ignore[arg-type]
                peer="203.0.113.10", month="2026-01", month_rx=0, month_tx=0,                          # type: ignore[arg-type]
                at="2026-01-15T12:00:00+03:00", handshake_at="2026-01-15T12:00:00+03:00")                                                  # type: ignore[arg-type]
    uplink = Uplink(iface="awg0", handshake="fresh", endpoint="vpn.example.org",                 # type: ignore[arg-type]
                    endpoint_is_ip=False, device="ab12cd34", rule=True, route=True)
    plumbing = Plumbing(unit="active", enabled=True, mark="confirmed", lan_addr=LAN_ADDR,              # type: ignore[arg-type]
                        router="192.168.50.1", installed=True, lan_if=lan_if,          # type: ignore[arg-type]
                        lan_fail=lan_fail, lan_holder=None if holder is None else holder[0],
                        lan_holder_addr=None if holder is None else holder[1])                  # type: ignore[arg-type]
    return Probe(link=link, uplink=uplink, table=None, plumbing=plumbing, checks=(), stale=Stale(), env=env, peer=None)


def _host_side(pkg: str, client: FakeHost, clock: FakeClock) -> Any:
    return importlib.import_module(pkg + "._host.core").Core(client, monotonic=clock.monotonic)


def lan_stand(tmp_path: str | Path, scene: Scene | None = None, *,
              clock: FakeClock | None = None) -> tuple[Stand, Scene, Any]:
    """Модуль `gw.lan` своей сборкой над `Scene` и его часть канала (`serves.Part`)."""
    from awgbot.agent.gw.lan import build as lan_build
    from awgbot.agent.gw.lan import serves as lan_serves
    clock = clock or (scene.clock if scene is not None else FakeClock())
    scene = scene or Scene(clock)
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    st = stand(lan_build.build, "gw.lan", tmp_path, role="gateway", clock=clock,
               host=_host_side("awgbot.agent.gw.lan", scene.host, clock), gwhost=scene.gw_host, channel=scene.channel,
               monotonic=clock.monotonic)
    return st, scene, lan_serves.Part(st.api)


def watch_tx(st: Stand, scene: Scene) -> None:
    """Отмечать вызовы службы хоста, сделанные внутри транзакции базы потока (глубина транзакции ядра)."""
    scene.in_tx = lambda: getattr(st.kernel._txl, "depth", 0) > 0                   # noqa: SLF001


def handler(part: Any, kind: str) -> Callable[[Mapping[str, Any]], None]:
    words = part.words()
    assert kind in words, f"часть gw.lan не разбирает слово {kind!r} (разбирает {sorted(words)})"
    return words[kind]                                                              # type: ignore[no-any-return]


def check(checks: tuple[Any, ...], code: str) -> Any:
    found = [c for c in checks if c.code == code]
    assert found, f"проверки {code!r} нет среди {[c.code for c in checks]}"
    return found[0]


__all__ = ["DOMAINS", "JOB", "LAN4", "LAN_ADDR", "LAN_IF", "NETS", "RESOLVER", "Scene", "at_of", "check", "handler",
           "lan_stand", "lists_word", "moment", "probe", "refusal", "server_word", "watch_tx", "zblob"]
