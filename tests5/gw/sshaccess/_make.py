"""Как тесты поднимают модуль `gw.sshaccess` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора (`gw/sshaccess/{api,model}.py`, общие `sshaccess/api.py`, `firewall/api.py::Inbound`):
- модуль исполняет три договора — свой `gw.sshaccess.Api`, `sshaccess.Api` целиком и `firewall.Inbound`; сборка
  отдаёт кортеж из трёх `Built` (свой первым, затем `sshaccess`, затем `firewall`);
- нужды: `gw.host.reassert(why, throttled)` (единственный путь к рестарту юнита), `gw.host.env()`,
  `gw.host.plumbing()` (подсети локальной сети `lan_nets`, `lan_nets6` — обход того же такта); сторона
  хоста — `fw.gw_local`, `fw.gw_local_put` (файл `firewall.env`), `fw.gw_set_put` (наборы с динамикой),
  `host.sshd_listening`,
  `sshd_effective`, `sshd_owner`, `port_busy`, `omv_firewall_rules`, `fw_rivals`, `sshd_port_put`,
  `port_put_result`, `job.wait` и `job.running` (задание `sshdport`);
- `follow(probe)` — шаг такта монитора по обходу `gw.host` (`Scene.probe(table)`: таблица такта, строки юнита, линк, его
  пир и обвязка — из ответов подставного `gw.host`, отказ его чтения — «не прочитано»); событие `evt_gateway_ssh_port_followed` (раз на значение, логическое имя
  `gw.sshaccess.port_told`); свой такт — `gw.sshaccess.change` (доведение принятой смены порта, событие
  `evt_gateway_ssh_port_change`).

Сборка — по докстроке `gw/sshaccess/build.py`:
- `build(base, *, host, gwhost, names, monotonic) -> (Built, Built, Built)`; `gwhost` — договор `gw.host.api.Api`;
  монотонные часы стенда идут и в сборку, и в сторону хоста (срок ожидания задания смены порта);
- сторона хоста — `gw.sshaccess._host.core.Core(host_client, monotonic=…)`;
- разрешение имён списка входа — порт `common/names.Names`: `resolve(name) -> list[str]` (адреса IPv4 и IPv6 без длины;
  имени нет — пусто; DNS молчит — `OSError`);
- подсети туннеля шлюза (`tunnel_nets4`) — `Env.client_subnet` и /30 линка; сервер (`server4`) — адрес второй
  стороны линка в ядре, запас — хост `Endpoint` стоящего конфига линка (сцена: `link_host`, `None` — не прочитан):
  в такте — из обхода (`Probe.env`, `link.addr`, `peer`, `plumbing.link_host`), вне такта — живьём
  (`gw.host.env()`, `link()`, `link_peer()`, `plumbing()`);
- подсети локальной сети — `gw.host.plumbing().lan_nets` / `lan_nets6` (сцена: `lan4`, `lan6`; `None` — не узнать);
  своих чтений маршрутов у модуля нет — подставная служба хоста `route.*` не знает;
- таблица обвязки (`table()`) — как её снял такт монитора: у обвязки нового образца все шесть наборов с динамикой;
  порты SSH таблицы задаёт одна функция `ports_of()` (форма `Table.ssh_ports` — её единственное место);
- канал действия — по актору вызова (`telegram:<номер>` — чат бота шлюза, `cli:<пользователь>` — терминал шлюза).

`Scene` — хост шлюза глазами модуля: файл `firewall.env` (поля `core.fw.model.GwLocal`), наборы с динамикой, sshd
(порты, владелец, задание смены порта), подсети локальной сети в обходе `gw.host`; общий журнал вызовов службы хоста и
`gw.host.reassert` по порядку (правило «таблица → sshd → возврат»).
"""
from __future__ import annotations

import importlib
from dataclasses import fields as dc_fields
from pathlib import Path
from typing import Any, Callable

from awgbot.agent.gw.host import api as gw_host_api
from awgbot.agent.gw.host.model import (Env, Link, LinkPeer, NamedSet, Plumbing, Probe, Reasserted, SshPort, Stale,
                                        Table, Uplink)
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan.doc import LinkConf
from awgbot.core.fw.model import GwLocal
from awgbot.core.host.model import PortHolder, PortPut, Rivals, SshdOwner
from awgbot.core.iface.model import LinkAddrs
from awgbot.core.job.model import Job, Started
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError, HostCode, HostRefusal
from tests5.kit import FakeClock, FakeHost, Stand, fake, stand

JOB = "0123456789abcdef"
CHAT = "telegram:100200300"
TERMINAL = "cli:root"

CLIENT_SUBNET = "10.8.0.0/24"          # подсеть пользователей сервера (туннель)
LINK_ADDR = "10.99.0.2/30"             # адрес шлюза в /30 линка
LINK_NET = "10.99.0.0/30"
SERVER = "203.0.113.10"                # хост Endpoint линка
ADMIN = "10.8.0.2"                     # устройство администратора (присланное документом)
LAN4 = "192.168.50.0/24"
LAN6 = "2001:db8:50::/64"
LAN_IF = "eth0"
LAN_ADDR = "192.168.50.2"              # адрес шлюза в локальной сети
PEER_NET = "192.168.60.0/24"
LOCAL6 = ("fe80::/10", "fc00::/7")     # локальные диапазоны IPv6 — в `lan6` всегда
WG_PUB = "AgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgI="   # base64 от 32 байт 0x02 — заглушка ключа


def link_conf_text() -> str:
    return ("[Interface]\nAddress = " + LINK_ADDR + "\n\n[Peer]\nPublicKey = " + WG_PUB
            + "\nAllowedIPs = 10.99.0.1/32\nEndpoint = " + SERVER + ":51820\n")


def refusal(op: str, code: str = "failed", why: str = "exit") -> HostRefused:
    return HostRefused(HostRefusal(op=op, code=code, why=why, detail="DUMMY"))     # type: ignore[arg-type]


class Names:
    """Порт сети модуля: разрешение имён. `answers[name]` — адреса; имени нет — пусто; `silent` — DNS молчит."""

    def __init__(self) -> None:
        self.answers: dict[str, list[str]] = {}
        self.silent = False
        self.asked: list[str] = []

    def resolve(self, name: str) -> list[str]:
        self.asked.append(name)
        if self.silent:
            raise OSError("DNS молчит")
        return list(self.answers.get(name, []))


class Scene:
    """Хост шлюза: файл `firewall.env`, наборы с динамикой, sshd, обвязка (с подсетями локальной сети)."""

    def __init__(self, *, file: dict[str, Any] | None = None, listening: tuple[int, ...] | None = (22,),
                 owner: str = "", lan4: tuple[str, ...] | None = (LAN4,), lan6: tuple[str, ...] | None = (LAN6,),
                 sets_absent: bool = False) -> None:
        self.host = FakeHost()
        self.file: dict[str, Any] = dict(file or {})          # поля GwLocal, которые записаны в файле
        self.listening = listening                            # None — служба хоста отказывает (не узнать)
        self.effective: tuple[int, ...] | None = None         # порты по конфигу (`sshd -T`): None — как слушает
        self.owner: str | None = owner                        # None — `sshd_owner` отказывает
        self.owner_detail = ""
        self.lan4 = lan4                                      # `Plumbing.lan_nets`: None — обход не узнал
        self.lan6 = lan6                                      # `Plumbing.lan_nets6`: None — не узнал или сегмента нет
        self.sets: dict[str, tuple[str, ...]] = {}
        self.sets_absent = sets_absent                         # обвязка прежнего вида: наборов нет
        self.busy: dict[int, str | None] = {}
        self.job_end: tuple[str, str | None] = ("ok", None)
        self.running = False                                   # `job.running` называет задание `sshdport`
        self.wait_unknown = False                              # `job.wait`: номер задания службе хоста неизвестен
        self.start_refusal: HostCode | None = None             # `host.sshd_port_put` отказывает этим кодом
        self.rivals = Rivals(ufw=False, firewalld=False)
        self.omv_rules = 0
        self.fail: dict[str, HostRefused] = {}
        self.journal: list[tuple[str, dict[str, Any]]] = []
        self.in_tx: Callable[[], bool] | None = None          # «идёт ли транзакция базы» — тест ставит над стендом
        self.under_tx: list[str] = []                         # вызовы службы хоста и обвязки внутри транзакции
        self.reasserts: list[Reasserted] = []                 # исходы `gw.host.reassert` по порядку (последний — дальше)
        self.live_table: Table | None = None                  # ответ `gw.host.table()`: None — служба хоста не ответила
        self.reassert_refusal: tuple[str, dict[str, object]] | None = None
        self.env = Env(client_subnet=CLIENT_SUBNET, link_if="awg-gw", admin_ips=(ADMIN,), lan_mode=True,   # type: ignore[arg-type]
                       lan_subnets=(LAN4,), peer_lan_nets=(PEER_NET,), resolver="10.8.0.1",                # type: ignore[arg-type]
                       channel_port=8787)                                                                    # type: ignore[arg-type]
        self.lan_addr: str | None = LAN_ADDR                  # `Plumbing.lan_addr`: None — обход не узнал
        self.link_host: str | None = SERVER                   # `Plumbing.link_host`: None — обход конфиг не прочитал
        h = self.host
        answers: dict[str, Callable[..., Any]] = {
            "fw.gw_local": self._local,
            "fw.gw_local_put": self._local_put,
            "fw.gw_set_put": self._set_put,
            "iface.addrs_all": lambda: (LinkAddrs(name=LAN_IF, addrs=("192.168.50.2/24",)),),            # type: ignore[arg-type]
            "host.sshd_listening": self._listening,
            "host.sshd_effective": lambda: self._listening() if self.effective is None else self.effective,
            "host.sshd_owner": self._owner,
            "host.omv_firewall_rules": lambda: self.omv_rules,
            "host.port_busy": self._busy,
            "host.fw_rivals": lambda: self.rivals,
            "host.sshd_port_put": self._start,
            "job.wait": self._wait,
            "job.running": self._running,
            "host.port_put_result": lambda job: PortPut(written=(), path="/etc/ssh/sshd_config", ports=(),
                                                        program=None),
        }
        for op, fn in answers.items():
            h.answer_with(op, self._logged(op, fn))
        self.gw_host = fake(gw_host_api.Api)
        g = self.gw_host
        g.answer_with("env", lambda: self.env)
        g.answer_with("plumbing", self._plumbing)
        g.answer_with("reassert", self._reassert)
        g.answer_with("table", self._live_table)
        g.answer_with("link", lambda: Link(up=True, alive=True, handshake="fresh", rx=0, tx=0,    # type: ignore[arg-type]
                                           addr=LINK_ADDR, peer=SERVER, month="2026-01", month_rx=0,      # type: ignore[arg-type]
                                           month_tx=0, at="2026-01-15T12:00:00+03:00",
                                           handshake_at="2026-01-15T12:00:00+03:00"))                  # type: ignore[arg-type]
        g.answer_with("link_conf", lambda: LinkConf(conf=link_conf_text()))
        g.answer_with("link_peer", lambda: LinkPeer(pub=WG_PUB, addr=SERVER, port=51820, handshake=None,  # type: ignore[arg-type]
                                                    alive=False))
        g.answer_with("uplink", lambda: Uplink(iface=None, handshake="absent", endpoint="",
                                               endpoint_is_ip=False, device="", rule=None, route=None))

    # ── обстановка ───────────────────────────────────────────────────────────
    def _logged(self, op: str, fn: Callable[..., Any]) -> Callable[..., Any]:
        def run(**args: Any) -> Any:
            self.journal.append((op, dict(args)))
            self._mark(op)
            err = self.fail.get(op)
            if err is not None:
                raise err
            return fn(**args)
        return run

    def _mark(self, op: str) -> None:
        if self.in_tx is not None and self.in_tx():
            self.under_tx.append(op)

    def refuse(self, op: str, code: str = "failed", why: str = "exit") -> None:
        self.fail[op] = refusal(op, code, why)

    def allow(self, op: str) -> None:
        self.fail.pop(op, None)

    def _local(self) -> GwLocal:
        return GwLocal(**self.file)

    def _local_put(self, patch: GwLocal) -> bool:
        before = dict(self.file)
        for f in dc_fields(GwLocal):
            value = getattr(patch, f.name)
            if value is not None:
                self.file[f.name] = value
        return self.file != before

    def _set_put(self, name: str, elems: tuple[str, ...]) -> bool:
        if self.sets_absent:
            raise refusal("fw.gw_set_put", "invalid", "absent")
        before = self.sets.get(name)
        self.sets[name] = tuple(elems)
        return before != tuple(elems)

    def _listening(self) -> tuple[int, ...]:
        if self.listening is None:
            raise refusal("host.sshd_listening", "failed", "timeout")
        return tuple(self.listening)

    def _owner(self) -> SshdOwner:
        if self.owner is None:
            raise refusal("host.sshd_owner")
        files = ("/etc/ssh/sshd_config",) if self.owner else ()
        return SshdOwner(kind=self.owner, port=None, detail=self.owner_detail, files=files)  # type: ignore[arg-type]

    def _busy(self, port: int) -> PortHolder | None:
        if port in self.busy:
            return PortHolder(proc=self.busy[port])
        if self.listening and port in self.listening:
            return PortHolder(proc="sshd")
        return None

    def _start(self, port: int) -> Started:
        if self.start_refusal is not None:
            raise HostRefused(HostRefusal(op="host.sshd_port_put", code=self.start_refusal, why="", detail="DUMMY"))
        return Started(job=JOB)

    def _running(self) -> tuple[Job, ...]:
        return (Job(id=JOB, kind="sshdport", ran=None),) if self.running else ()

    def _wait(self, id: str, seconds: int) -> Job:
        if self.wait_unknown:
            raise HostRefused(HostRefusal(op="job.wait", code="invalid", why="unknown", detail="DUMMY"))
        end, why = self.job_end
        ran = Ran(end=end, how="done" if end == "ok" else None, why=why)            # type: ignore[arg-type]
        if end == "ok":
            puts = [a["port"] for op, a in self.journal if op == "host.sshd_port_put"]
            self.listening = (int(puts[-1]),)
        return Job(id=id, kind="sshdport", ran=ran)                                 # type: ignore[arg-type]

    def _plumbing(self) -> Plumbing:
        return Plumbing(unit="active", enabled=True, mark="confirmed", lan_addr=self.lan_addr,             # type: ignore[arg-type]
                        router="192.168.50.1", installed=True,                       # type: ignore[arg-type]
                        lan_if=LAN_IF, lan_fail="", lan_nets=self.lan4, lan_nets6=self.lan6,               # type: ignore[arg-type]
                        link_host=self.link_host)

    def _reassert(self, why: str, throttled: bool = False) -> Reasserted:
        self.journal.append(("gw.host.reassert", {"why": why, "throttled": throttled}))
        self._mark("gw.host.reassert")
        if self.reassert_refusal is not None:
            name, data = self.reassert_refusal
            raise ApiError(name, data)
        if not self.reasserts:
            return Reasserted(state="done")
        return self.reasserts.pop(0) if len(self.reasserts) > 1 else self.reasserts[0]

    def _live_table(self) -> Table:
        self.journal.append(("gw.host.table", {}))
        if self.live_table is None:
            raise HostRefused(HostRefusal(op="fw.gw_table", code="unavailable"))
        return self.live_table

    def probe(self, tab: Table | None) -> Probe:
        """Обход такта глазами модуля: таблица `tab`; строки юнита, линк, его пир и обвязка — то, что сейчас отвечает
        подставной `gw.host` (отказ его чтения строк юнита или пира — обход их не прочитал, `None`)."""
        g = self.gw_host
        return Probe(link=g.link(), uplink=g.uplink(), table=tab, plumbing=self._plumbing(), checks=(), stale=Stale(),
                     env=_unread_none(g.env), peer=_unread_none(g.link_peer))

    # ── журнал ───────────────────────────────────────────────────────────────
    def ops(self, prefix: str = "") -> list[str]:
        return [op for op, _ in self.journal if op.startswith(prefix)]

    def reasserted(self) -> list[str]:
        """Поводы перевыставления обвязки по порядку."""
        return [str(a["why"]) for op, a in self.journal if op == "gw.host.reassert"]

    def local_puts(self) -> list[GwLocal]:
        return [a["patch"] for op, a in self.journal if op == "fw.gw_local_put"]

    def set_puts(self, name: str) -> list[tuple[str, ...]]:
        return [tuple(a["elems"]) for op, a in self.journal if op == "fw.gw_set_put" and a["name"] == name]

    def port_writes(self) -> list[tuple[str, Any]]:
        """Записи порта по порядку: в файл (`ssh_port`), перевыставление по порту, задание sshd."""
        out: list[tuple[str, Any]] = []
        for op, a in self.journal:
            if op == "fw.gw_local_put" and a["patch"].ssh_port is not None:
                out.append(("file", int(a["patch"].ssh_port)))
            elif op == "gw.host.reassert" and a["why"] == "ssh_port":
                out.append(("reassert", "ssh_port"))
            elif op == "host.sshd_port_put":
                out.append(("sshd", int(a["port"])))
        return out


def _unread_none(read: Callable[[], Any]) -> Any:
    try:
        return read()
    except (HostRefused, ApiError):
        return None


DYN_SETS = ("ssh_allow4", "tunnel_ssh4", "server4", "lan4", "lan6")


def ports_of(ports: tuple[int, ...]) -> Any:
    """Порты SSH в правилах таблицы — в форме `gw.host.model.Table.ssh_ports` (единственное место этой формы)."""
    return tuple(SshPort(chain="input", port=p) for p in ports)   # type: ignore[arg-type]


def table(*, ports: tuple[int, ...] = (22,), ssh_filter: bool = False, chains: tuple[str, ...] = ("input", "tunnel_in"),
          present: bool = True, sets: tuple[str, ...] = DYN_SETS) -> Table:
    """Таблица обвязки, как её снял такт монитора (`gw.host.model.Table`); наборы с динамикой — пустыми."""
    return Table(present=present, chains=chains, sets=tuple(NamedSet(name=s, items=()) for s in sets),
                 masq_ifaces=(), router_masq=(), ssh_ports=ports_of(ports), ssh_filter=ssh_filter)


def _host_side(pkg: str, client: FakeHost, clock: FakeClock) -> Any:
    return importlib.import_module(pkg + "._host.core").Core(client, monotonic=clock.monotonic)


def gw_ssh_stand(tmp_path: str | Path, scene: Scene | None = None, *, names: Names | None = None,
                 clock: FakeClock | None = None) -> tuple[Stand, Scene, Names]:
    """Модуль `gw.sshaccess` своей сборкой над `Scene` (по умолчанию: sshd на 22, файл пуст, фильтр выключен)."""
    from awgbot.agent.gw.sshaccess import build as gw_ssh_build
    scene = scene or Scene()
    names = names or Names()
    clock = clock or FakeClock()
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    st = stand(gw_ssh_build.build, "gw.sshaccess", tmp_path, role="gateway", clock=clock,
               host=_host_side("awgbot.agent.gw.sshaccess", scene.host, clock), gwhost=scene.gw_host, names=names,
               monotonic=clock.monotonic)
    return st, scene, names


def restart(st: Stand, scene: Scene) -> Stand:
    """Перезапуск процесса глазами модуля: новая сборка над той же базой, часами и хостом; память процесса — с нуля."""
    from awgbot.agent.gw.sshaccess import build as gw_ssh_build
    from tests5.kit.sched import ManualSched
    made = gw_ssh_build.build(st.base, host=_host_side("awgbot.agent.gw.sshaccess", scene.host, st.clock),
                              gwhost=scene.gw_host, names=Names(), monotonic=st.clock.monotonic)
    sched = ManualSched(st.name, role="gateway", order=st.sched.order)
    sched.add_all(made[0].jobs)
    st.kernel.on_commit(sched.committed)
    return Stand(made[0], tuple(made[1:]), st.base, st.kernel, st.clock, st.events, st.conf, sched, st.definition)


NEW_CHAINS = ("input", "tunnel_in", "ssh_in")          # обвязка нового образца: есть цепочка фильтра снаружи
OLD_CHAINS = ("input", "tunnel_in")


def walk(st: Stand, scene: Scene, chains: tuple[str, ...] | None = NEW_CHAINS) -> None:
    """Такт монитора отдал модулю таблицу своего обхода (`follow`) — с этими цепочками; `None` — таблица не
    прочиталась. Журнал после шага — пуст (тест смотрит то, что идёт после)."""
    port = tuple(scene.listening or (22,))[:1]
    st.api.follow(scene.probe(None if chains is None else table(ports=port, chains=chains)))
    scene.journal.clear()


def watch_tx(st: Stand, scene: Scene) -> None:
    """Отмечать вызовы службы хоста и перевыставления обвязки, сделанные внутри транзакции базы потока."""
    scene.in_tx = lambda: getattr(st.kernel._txl, "depth", 0) > 0                     # noqa: SLF001


def extra(st: Stand, name: str) -> Any:
    """Исполнитель общего договора, который собран вместе с модулем (`sshaccess`, `firewall`)."""
    for b in st.extra:
        if b.name == name:
            return b.api
    raise AssertionError(f"сборка gw.sshaccess не отдала {name!r} (отдала {[b.name for b in st.extra]})")


def ssh(st: Stand) -> Any:
    return extra(st, "sshaccess")


def fw(st: Stand) -> Any:
    return extra(st, "firewall")


def check(checks: tuple[Any, ...], code: str) -> Any:
    found = [c for c in checks if c.code == code]
    assert found, f"проверки {code!r} нет среди {[c.code for c in checks]}"
    return found[0]


def nets(items: Any) -> set[Any]:
    """Записи набора как сети (адрес — /32 или /128): форма записи — дело службы хоста."""
    import ipaddress
    return {ipaddress.ip_network(x, strict=False) for x in items}


__all__ = ["ADMIN", "CHAT", "CLIENT_SUBNET", "JOB", "LAN4", "LAN_ADDR", "LAN6", "LINK_NET", "LOCAL6", "NEW_CHAINS", "Names",
           "OLD_CHAINS", "PEER_NET", "SERVER", "Scene", "TERMINAL", "check", "extra", "fw", "gw_ssh_stand", "nets",
           "refusal", "restart", "ssh", "table", "walk", "watch_tx"]
