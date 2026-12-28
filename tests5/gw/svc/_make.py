"""Как тесты поднимают модуль `gw.svc` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора (`gw/svc/{api,model}.py`, `wire/gwchan/services.py`):
- три операции (`state`, `scan`, `observe`); такт `gw.svc.scan` (раз в `SCAN_EVERY_S`, сдвиг 40 %); событий нет,
  проверки группы `svc` уведомлений не дают;
- обзор mDNS своей сети: появление — сразу, исчезновение — после `GONE_AFTER` обзоров подряд; список изменился —
  серверу словом `svc`, если сессия открыта;
- записи соседей от сервера (`peer_svc`) — недоверенные: чистка по подсетям соседей из юнита обвязки
  (`Env.peer_lan_nets`), затем `lan.services_put(services, nets)` типом; ответ `peer_svc_ack` (причина —
  `reasons.SvcWhy`); поле `hello.svc_hash`;
- нужды: `gw.host.env()`, `reassert("peer_services", throttled)`; `gw.channel`; сторона хоста — `dns.mdns_ready`,
  `dns.mdns_browse`, `lan.services_put` (+ `job.wait`), `unit.state` (avahi).

Сборка — по докстроке `gw/svc/build.py`:
- `build(base, *, host, gwhost, channel) -> Built`;
- сторона хоста — `gw.svc._host.core.Core(host_client, monotonic=…)` (монотонные часы стенда — срок ожидания
  задания); отдаёт ли свой резолвер записи соседей — `dns.query_local` (`peers_served`: да, нет, `None` — отказ);
- часть канала — `gw/svc/serves.py::Part(svc_api)`; слово разбирается в обработчике сразу; обработчику отдаётся
  тело, как его разобрал словарь;
- слова серверу — `channel.send` либо `channel.queue` (тест принимает оба пути);
- `nets` в `lan.services_put` — свои подсети (`Env.lan_subnets`: зоны обзора DNS-SD для устройств своей сети, как
  в 4.2.0); запись соседа → `SmbService(name=n, host=h, addr=a, port=p)`;
- `Smb.own` — имена своих серверов (имя инстанса mDNS).

Ручки сцены: `ready` — есть ли программа обзора (`dns.mdns_ready`); `avahi` — состояние демона обзора (ответ
`unit.state`); `svc_end` — исход задания записей соседей.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server, State
from awgbot.agent.gw.host import api as gw_host_api
from awgbot.agent.gw.host.model import Env, Plumbing, Probe, Reasserted
from awgbot.agent.wire.gwchan import kinds, services
from awgbot.core.dns.model import MdnsFound
from awgbot.core.job.model import Job, Started
from awgbot.core.model import Ran
from awgbot.core.unit.model import UnitState
from tests5.kit import FakeClock, FakeHost, Stand, fake, stand
from tests5.kit.hostlog import refusal

from .._scene import GwScene, handler, host_side, quiet_probe, server_now

JOB = "00000000000000f1"
LAN4 = "192.168.50.0/24"
PEER_NET = "192.168.60.0/24"
SMB = "_smb._tcp"
NAS = MdnsFound(name="NAS", host="nas.local", addr="192.168.50.10", port=445)       # type: ignore[arg-type]


class Scene(GwScene):
    """Хост шлюза для SMB в туннеле: обзор mDNS, помощник записей соседей, канал и обвязка."""

    def __init__(self, *, lan_subnets: tuple[str, ...] = (LAN4,), peer_nets: tuple[str, ...] = (PEER_NET,),
                 online: bool = True) -> None:
        super().__init__()
        self.host = FakeHost()
        self.lan_subnets = lan_subnets
        self.peer_nets = peer_nets
        self.online = online
        self.found: tuple[MdnsFound, ...] = ()
        self.ready = True
        self.svc_end: tuple[str, str | None] = ("ok", None)
        self.peers_served: bool | None = True              # отдаёт ли свой резолвер записи соседей; None — отказ
        self.avahi = "active"                               # демон обзора (`unit.state` avahi)
        h = self.host
        for op, fn in {
            "dns.mdns_ready": lambda: self.ready,
            "dns.mdns_browse": lambda service: self.found,
            "lan.services_put": lambda services, nets: Started(job=JOB),            # type: ignore[arg-type]
            "job.wait": self._wait,
            "unit.state": lambda name: UnitState(active=self.avahi, file_state="enabled",           # type: ignore[arg-type]
                                                 result="success"),
            "dns.query_local": self._query,
        }.items():
            h.answer_with(op, self._logged(op, fn))
        self.gw_host = fake(gw_host_api.Api)
        g = self.gw_host
        g.answer_with("env", lambda: Env(client_subnet="10.8.0.0/24", link_if="awg-gw", admin_ips=(),     # type: ignore[arg-type]
                                         lan_mode=True, lan_subnets=self.lan_subnets,                    # type: ignore[arg-type]
                                         peer_lan_nets=self.peer_nets, resolver="10.8.0.1",              # type: ignore[arg-type]
                                         channel_port=8787))                                              # type: ignore[arg-type]
        g.answer_with("plumbing", lambda: Plumbing(unit="active", enabled=True, mark="confirmed",       # type: ignore[arg-type]
                                                   lan_addr="192.168.50.2", router="192.168.50.1",    # type: ignore[arg-type]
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

    def probe(self) -> Probe:
        """Обход такта для шага монитора; модулю из него нужны только строки юнита."""
        return quiet_probe(self.gw_host)

    def _query(self, name: str, qtype: str, qclass: str) -> tuple[str, ...]:
        if self.peers_served is None:
            raise refusal("dns.query_local", "failed", "timeout")
        return ("Media._smb._tcp.awg.internal.",) if self.peers_served else ()

    def _wait(self, id: str, seconds: int) -> Job:
        end, why = self.svc_end
        ran = Ran(end=end, how="done" if end == "ok" else None, why=why,               # type: ignore[arg-type]
                  text="" if end == "ok" else "DUMMY")
        return Job(id=id, kind="lansvc", ran=ran)                                   # type: ignore[arg-type]

    # ── журнал ───────────────────────────────────────────────────────────────
    def puts(self) -> list[tuple[tuple[Any, ...], tuple[str, ...]]]:
        """Вызовы `lan.services_put`: (записи, подсети)."""
        return [(tuple(a["services"]), tuple(a["nets"])) for op, a in self.journal if op == "lan.services_put"]

    def notes(self) -> list[str]:
        return [str(c.args["broken"]) for c in self.channel.calls
                if c.op == "retry_note" and c.args["delivery"] == "peer_svc"]


def peer_svc(*records: services.Service, hash_: str | None = None) -> Mapping[str, Any]:
    """Тело слова `peer_svc`, как его разобрал словарь."""
    items = services.pack(records)
    body = {"t": "peer_svc", "hash": hash_ if hash_ is not None else services.feed_hash(records), "items": items}
    return kinds.parse("server", body).body                                       # type: ignore[arg-type]


def record(addr: str, name: str = "Media", host: str = "media", port: int = 445) -> services.Service:
    return services.Service(t=SMB, n=name, h=host, p=port, a=addr)


def svc_stand(tmp_path: str | Path, scene: Scene | None = None, *,
              clock: FakeClock | None = None) -> tuple[Stand, Scene, Any]:
    """Модуль `gw.svc` своей сборкой над `Scene` и его часть канала (`serves.Part`)."""
    from awgbot.agent.gw.svc import build as svc_build
    from awgbot.agent.gw.svc import serves as svc_serves
    scene = scene or Scene()
    clock = clock or FakeClock()
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    st = stand(svc_build.build, "gw.svc", tmp_path, role="gateway", clock=clock,
               host=host_side("awgbot.agent.gw.svc", scene.host, clock), gwhost=scene.gw_host, channel=scene.channel)
    return st, scene, svc_serves.Part(st.api)


__all__ = ["JOB", "LAN4", "NAS", "PEER_NET", "SMB", "Scene", "handler", "peer_svc", "record", "refusal",
           "server_now", "svc_stand"]
