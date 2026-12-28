"""Подставной шлюз стенда `gw.host`: юнит обвязки, его строки, конфиги, ядро, таблица — глазами службы хоста.

Константы сцены, заглушки ключей (сборкой в коде), подставные сеть имён и служба хоста. Как стенд поднимает модуль и
какие догадки он держит — `_make.py`.
"""
from __future__ import annotations

import base64
import re
import socket
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import wgconf
from awgbot.agent.wire.gwchan.doc import ENV_KEYS, LinkConf, UplinkConf
from awgbot.core.fw.model import Forward, GwPort, GwSet, GwTable
from awgbot.core.iface.model import Handshake, Params, PeerSeen, PeerState
from awgbot.core.job.model import Job, Started
from awgbot.core.link.model import Conf, GwEnv, GwEnvPut, GwState
from awgbot.core.model import Ran
from awgbot.core.route.model import DefaultRoute, GwPolicy
from awgbot.core.unit.model import UnitState
from awgbot.proto.errors import HostRefusal
from tests5.kit import FakeClock, FakeHost

ROOT = Path(__file__).resolve().parents[3]


def key(byte: int) -> str:
    """Ключ WireGuard сборкой в коде (base64 от 32 одинаковых байт) — заглушка, а не настоящий ключ."""
    return base64.b64encode(bytes([byte]) * 32).decode()


LINK_PRIV = key(0x11)            # закрытый ключ линка шлюза
SRV_PUB = key(0x22)              # ключ сервера в линке
LINK_PSK = key(0x33)
UPLINK_PUB = key(0x44)           # ключ признания аплинка (устройство администратора)
UPLINK_PREV = key(0x55)
UPLINK_PRIV = key(0x66)          # закрытый ключ устройства аплинка
UPLINK_SRV = key(0x77)           # ключ сервера в аплинке
UPLINK_NEW_PRIV = key(0x6A)      # закрытый ключ нового конфига аплинка
GW_PUB = key(0x88)
NEW_PUB = key(0x99)              # новый ключ признания
SECRETS = (LINK_PRIV, LINK_PSK, UPLINK_PRIV, UPLINK_NEW_PRIV)

LINK_IF = "awglink"
UPLINK_IF = "awgup"
LAN_IF = "end0"
UNIT = "awg-link-gw.service"
LINK_NET = "198.51.100.0/30"
LINK_ADDR = "198.51.100.2/30"
CLIENT = "198.51.100.64/26"
ADMIN = "198.51.100.66"
LAN = "192.0.2.0/24"
LAN6 = "2001:db8:50::/64"        # префикс IPv6 сегмента интерфейса маршрута по умолчанию
LAN_ADDR = "192.0.2.2"
ROUTER = "192.0.2.1"
PEER_LAN = "203.0.113.128/25"
SRV_IP = "203.0.113.10"           # публичный адрес сервера за именем
MOVED_IP = "203.0.113.20"         # куда имя переехало
NAME = "vpn.example.org"
CHANNEL_PORT = 8787
JOB = "0123456789abcdef"


def _script_nets(name: str) -> tuple[str, ...]:
    """Диапазоны из скрипта обвязки поставки (`TG_NETS`, `GH_NETS`): таблицу на месте ставит он, и стенд «всё стоит»
    несёт ровно их."""
    text = (ROOT / "install" / "routing-gw-setup.sh").read_text(encoding="utf-8")
    m = re.search(rf'^{name}="([^"]*)"', text, re.M)
    assert m, f"в скрипте обвязки нет {name}"
    return tuple(m.group(1).split())


TG_NETS = _script_nets("TG_NETS")
GH_NETS = _script_nets("GH_NETS")

LINK_TEXT = f"""# awg-bot: контракт линка 1
[Interface]
Address = {LINK_ADDR}
PrivateKey = {LINK_PRIV}
Jc = 4

[Peer]
PublicKey = {SRV_PUB}
PresharedKey = {LINK_PSK}
Endpoint = {NAME}:51821
AllowedIPs = {CLIENT}, {LINK_NET}
PersistentKeepalive = 25
"""
LINK_KA = LINK_TEXT.replace("PersistentKeepalive = 25", "PersistentKeepalive = 25-35")       # syncconf
LINK_MOVED = LINK_TEXT.replace(f"Endpoint = {NAME}:51821", f"Endpoint = {SRV_IP}:51821")     # перезапуск


def uplink_text(endpoint: str = f"{NAME}:51820", priv: str = UPLINK_PRIV) -> str:
    return (f"[Interface]\nPrivateKey = {priv}\nAddress = 198.51.100.9/32\nTable = off\n\n"
            f"[Peer]\nPublicKey = {UPLINK_SRV}\nEndpoint = {endpoint}\nAllowedIPs = 0.0.0.0/0\n")


UPLINK_TEXT = uplink_text()
UPLINK_NEW = uplink_text(priv=UPLINK_NEW_PRIV)

ENV = {"CLIENT_SUBNET": CLIENT, "ADMIN_IPS": ADMIN, "LAN_MODE": "1", "LAN_SUBNETS": LAN, "RESOLVER": ROUTER,
       "PEER_LAN_NETS": PEER_LAN, "LINK_CHANNEL_PORT": str(CHANNEL_PORT)}
assert tuple(ENV) == ENV_KEYS


def env_put(**changes: str) -> dict[str, str]:
    """Раздел env документа: все ключи, названные — с новыми значениями."""
    out = dict(ENV)
    out.update(changes)
    return out


def link_conf(text: str = LINK_TEXT) -> LinkConf:
    return LinkConf(conf=text)


def uplink_conf(text: str = UPLINK_NEW, pub: str = NEW_PUB, prev: str = UPLINK_PUB) -> UplinkConf:
    return UplinkConf(conf=text, pubkey=pub, prev_pubkey=prev)


class Killed(BaseException):
    """Процесс агента убит посреди вызова (не `Exception`: тело его не ловит)."""


def refusal(op: str, code: str = "failed", why: str = "exit", detail: str = "DUMMY") -> HostRefused:
    return HostRefused(HostRefusal(op=op, code=code, why=why, detail=detail))  # type: ignore[arg-type]


def ran(end: str = "ok", how: str | None = None, why: str | None = None, text: str = "") -> Ran[Any]:
    return Ran(end=end, how=how, why=why, text=text)  # type: ignore[arg-type]


class FakeDns:
    """Резолвер аплинка (кэш системного резолвера) и авторитетная запись."""

    def __init__(self) -> None:
        self.cache: dict[str, tuple[str, ...]] = {NAME: (SRV_IP,)}
        self.auth: dict[str, tuple[tuple[str, ...], int]] = {}
        self.lookups: list[str] = []
        self.asked: list[str] = []

    def resolve4(self, host: str, timeout: float) -> str:
        self.lookups.append(host)
        got = self.cache.get(host, ())
        return got[0] if got else ""

    def authoritative(self, name: str) -> tuple[tuple[str, ...], int] | None:
        self.asked.append(name)
        return self.auth.get(name)


@dataclass
class Scene:
    """Шлюз глазами службы хоста: юнит обвязки, его строки, конфиги линка и аплинка, ядро, таблица, маршрут. Отвечает
    из своего состояния; `fail(op, ...)` — следующие исходы операции отказом или прерыванием; `on(op, fn)` — крючок
    перед ответом (что сделать, пока модуль внутри вызова)."""

    clock: FakeClock = field(default_factory=FakeClock)
    unit: str = "active"
    unit_file: str = "enabled"
    unit_seq: list[str] = field(default_factory=list)          # следующие ответы `unit.state` (потом — `unit`)
    unit_job: bool = False                                      # за юнитом стоит задание systemd
    unit_result: str = "success"                                # итог последнего прогона юнита
    unit_restarts: int | None = 0                               # `NRestarts` юнита (`None` — systemd не назвал)
    state: GwState = field(default_factory=lambda: GwState(
        installed=True, applied=True, mark="confirmed", gateway_pubkey=UPLINK_PUB,  # type: ignore[arg-type]
        uplink="unchanged", uplink_if=UPLINK_IF, lan_mode=True, lan_if=LAN_IF,
        lan_addr=LAN_ADDR, lan_fail="", ssh_port=22, ssh_filter=False, router=ROUTER))
    env: GwEnv = field(default_factory=lambda: GwEnv(
        client_subnet=CLIENT, link_if=LINK_IF, admin_ips=(ADMIN,), lan_mode=True,  # type: ignore[arg-type]
        lan_subnets=(LAN,), resolver=ROUTER, peer_lan_nets=(PEER_LAN,), link_channel_port=CHANNEL_PORT,
        gateway_pubkey=UPLINK_PUB, gateway_prev_pubkey=None))
    link_text: str | None = LINK_TEXT
    uplink: str | None = UPLINK_TEXT
    link_hs: int | None = None                 # эпоха рукопожатия линка (`None` — не было); ставит `__post_init__`
    link_present: bool = True
    link_live: str = f"{SRV_IP}:51821"
    link_peers: int = 1                        # пиров линка в ядре
    link_rx: int = 1000
    link_tx: int = 2000
    link_after: str = "fresh"                  # после перезапуска линка: fresh — рукопожатие через 5 с; none — нет
    link_how: str = "syncconf"                 # как скрипт ставит отличающийся конфиг линка
    uplink_hs: int | None = None
    uplink_live: str = SRV_IP                  # адрес второй стороны аплинка в ядре
    uplink_after: str = "fresh"                # после постановки аплинка: рукопожатие через 5 с / нет
    table: GwTable = field(default_factory=lambda: GwTable(
        present=True, sets=(GwSet(name="lan4", elems=(LAN,)), GwSet(name="peer_nets4", elems=(PEER_LAN,)),
                            GwSet(name="tunnel_nets4", elems=(CLIENT, LINK_NET)), GwSet(name="tg_nets4", elems=TG_NETS),
                            GwSet(name="gh_nets4", elems=GH_NETS)),
        chains=("input", "forward", "postrouting", "tunnel_in", "output"), masq_ifaces=(LAN_IF, UPLINK_IF),
        router_masq=(ROUTER,), ssh_ports=(GwPort(chain="tunnel_in", port=22),)))
    tables: list[GwTable] = field(default_factory=list)        # следующие ответы `fw.gw_table` (потом — `table`)
    forward: Forward = field(default_factory=lambda: Forward(policy=None, accepts=(), ip_forward=True))
    route: DefaultRoute = field(default_factory=lambda: DefaultRoute(present=True, dev=LAN_IF, via=ROUTER))  # type: ignore[arg-type]
    policy: GwPolicy = field(default_factory=lambda: GwPolicy(rule=True, route=True))
    issued: str | None = None                  # метка выпуска на хосте
    reasserts: list[Any] = field(default_factory=list)         # исходы `gw_reassert` по порядку (потом — ok)
    link_runs: list[Any] = field(default_factory=list)         # исходы `gw_link_apply` по порядку (потом — по виду)
    begins: list[Any] = field(default_factory=list)            # исходы `gw_uplink_begin`
    ends: list[Any] = field(default_factory=list)              # исходы `gw_uplink_end`
    joins: list[Any] = field(default_factory=list)             # исходы `gw_join`
    job_polls: int = 0                         # сколько `job.wait` задание ещё идёт
    job_running: bool = False                  # задание `gwjoin` идёт: второе служба хоста не запускает (`busy{job}`)
    job_ran: Any = None                        # итог задания `gwjoin` (`None` — ok/done)
    peer_sets: list[tuple[str, str, str]] = field(default_factory=list)     # (iface, pub, endpoint)
    rebinds: list[str] = field(default_factory=list)            # интерфейсы, которым сменили исходный порт
    sleeps: list[float] = field(default_factory=list)
    lock_held: bool = False                    # замок обвязки у службы хоста (транзакция аплинка)
    uplink_backup: tuple[str | None, GwEnv] | None = None
    kill_on_sleep: bool = False                # следующая пауза пробы — процесс убит
    pubs: dict[str, str] = field(default_factory=dict)          # ключ устройства конфига по интерфейсу
    others: list[str] = field(default_factory=list)             # прочие живые интерфейсы AWG (конфиг — в `pubs`)

    def __post_init__(self) -> None:
        self.host = FakeHost()
        self.dns = FakeDns()
        self.connected = True                      # шлюз подключён: администратор у него назначен
        self.link_hs = self.epoch() - 30
        self.uplink_hs = self.epoch() - 30
        self._future: dict[str, int] = {}
        self._fails: dict[str, list[BaseException]] = {}
        self._hooks: dict[str, Callable[..., None]] = {}
        self.trail: list[tuple[int, str]] = []     # (поток, операция) каждого вызова службы хоста — по порядку входа
        h = self.host
        for op, fn in {
            "link.gw_state": self._gw_state, "link.gw_env": lambda: self.env, "link.gw_env_put": self._env_put,
            "link.gw_link_get": self._link_get, "link.gw_issued": lambda: self.issued,
            "link.gw_issued_put": self._issued_put, "link.gw_link_apply": self._link_apply,
            "link.gw_uplink_begin": self._begin, "link.gw_uplink_end": self._end, "link.gw_join": self._join,
            "link.gw_join_finish": self._join_finish,
            "link.gw_reassert": self._reassert, "job.wait": self._wait, "job.running": lambda: (),
            "fw.gw_table": self._table, "fw.gw_forward": lambda: self.forward,
            "route.default_route": lambda: self.route,
            "route.link_routes": lambda dev: (LAN,) if dev == self.route.dev else (),
            "route.link_routes6": lambda dev: (LAN6,) if dev == self.route.dev else (),
            "route.gw_policy": lambda table, mark, uplink: self.policy,
            "route.gw_policy_put": self._policy_put, "iface.show": self._show, "iface.handshake": self._handshake,
            "iface.handshakes": self._handshakes,
            "iface.names": self._names, "iface.params": self._params,
            "iface.live_addrs": lambda iface: (LINK_ADDR,) if iface == self.env.link_if else (),
            "iface.restart": self._restart, "iface.peer_endpoint_live": self._peer_set,
            "iface.rebind": self._rebind,
            "unit.state": self._unit_state, "net.socket": self._socket,
        }.items():
            h.answer_with(op, self._wrapped(op, fn))

    # ── сценарий ─────────────────────────────────────────────────────────────
    def epoch(self) -> int:
        return int(self.clock.now().timestamp())

    def fail(self, op: str, error: BaseException | None = None, times: int = 1) -> "Scene":
        """Следующие `times` вызовов `op` — отказ службы хоста (по умолчанию `failed{why: exit}`) или `error`."""
        self._fails.setdefault(op, []).extend([error or refusal(op)] * times)
        return self

    def kill_after(self, op: str) -> "Scene":
        """Процесс агента убит сразу после того, как `op` исполнилась: следующий опрос рукопожатия или пауза — `Killed`."""
        def arm(**_: Any) -> None:
            self.kill_on_sleep = True
            self.fail("iface.show", Killed()).fail("iface.handshake", Killed())
        return self.on(op, arm)

    def revive(self) -> "Scene":
        """Новый процесс агента: несработавшие «убийства» снимаются."""
        self.kill_on_sleep = False
        self._hooks.clear()
        for op in ("iface.show", "iface.handshake"):
            self._fails[op] = [e for e in self._fails.get(op, []) if not isinstance(e, Killed)]
        return self

    def mend(self, op: str) -> "Scene":
        """Снять оставшиеся отказы `op`: служба хоста снова отвечает."""
        self._fails.pop(op, None)
        return self

    def on(self, op: str, fn: Callable[..., None]) -> "Scene":
        """Крючок перед ответом `op` (аргументы — именами); один раз."""
        self._hooks[op] = fn
        return self

    def sleep(self, seconds: float) -> None:
        if self.kill_on_sleep:
            self.kill_on_sleep = False
            raise Killed()
        self.sleeps.append(seconds)
        self.clock.shift(seconds=seconds)

    def link_age(self, seconds: int | None) -> None:
        self.link_hs = None if seconds is None else self.epoch() - seconds

    def uplink_age(self, seconds: int | None) -> None:
        self.uplink_hs = None if seconds is None else self.epoch() - seconds

    def ops(self, prefix: str = "") -> list[str]:
        return [op for op in self.host.ops() if op.startswith(prefix)]

    def calls(self, op: str) -> list[Any]:
        return list(self.host.calls_of(op))

    def writes(self) -> list[str]:
        """Записи на хосте по порядку (что модуль тронул)."""
        acts = ("link.gw_env_put", "link.gw_link_apply", "link.gw_reassert", "link.gw_uplink_begin",
                "link.gw_uplink_end", "link.gw_join", "link.gw_join_finish", "link.gw_issued_put",
                "iface.restart", "iface.peer_endpoint_live", "iface.rebind", "route.gw_policy_put")
        return [op for op in self.host.ops() if op in acts]

    # ── ответы ───────────────────────────────────────────────────────────────
    def _wrapped(self, op: str, fn: Callable[..., Any]) -> Callable[..., Any]:
        def run(**args: Any) -> Any:
            self.trail.append((threading.get_ident(), op))
            hook = self._hooks.pop(op, None)
            if hook is not None:
                hook(**args)
            queue = self._fails.get(op)
            if queue:
                raise queue.pop(0)
            return fn(**args)
        return run

    def _gw_state(self) -> GwState:
        return replace(self.state, uplink_if=self.state.uplink_if if self.uplink is not None else None)

    def _unit_state(self, name: str) -> UnitState:
        if name != UNIT:
            return UnitState(active="active", file_state="enabled", result="success")
        active = self.unit_seq.pop(0) if self.unit_seq else self.unit
        if active == "":
            return UnitState(active="", file_state="", result="")
        return UnitState(active=active, file_state=self.unit_file, result=self.unit_result,  # type: ignore[arg-type]
                         job=self.unit_job, restarts=self.unit_restarts)

    def _env_put(self, patch: GwEnv, drop: tuple[str, ...] = ()) -> GwEnvPut:
        named = [k for k, v in vars(patch).items() if v is not None] + list(drop)
        prev = {k: getattr(self.env, k) for k in named}
        new = {k: v for k, v in vars(patch).items() if v is not None}
        new.update({k: None for k in drop})
        before = self.env
        self.env = replace(self.env, **new)
        return GwEnvPut(changed=self.env != before, prev=GwEnv(**{k: v for k, v in prev.items() if v is not None}),
                        dropped=tuple(k for k in named if prev[k] is None))  # type: ignore[arg-type]

    def _link_get(self, kind: str) -> Conf | None:
        text = self.link_text if kind == "link" else self.uplink if kind == "uplink" else None
        return None if text is None else wgconf.to_lines(text, kind)  # type: ignore[arg-type]

    def _issued_put(self, at: str) -> bool:
        same = self.issued == at
        self.issued = at
        return not same

    def _relink(self, how: str) -> None:
        if how == "restarted" and self.link_after == "fresh":
            self._future[LINK_IF] = self.epoch() + 5

    def _link_apply(self, conf: Conf, iface_nets: tuple[str, ...], extra: GwEnv | None = None) -> Ran[Any]:
        if self.link_runs:
            out = self.link_runs.pop(0)
            if isinstance(out, BaseException):
                raise out
            if out.end != "ok":
                return out              # type: ignore[no-any-return]
        text = wgconf.from_lines(conf)
        how = "unchanged" if text == self.link_text else self.link_how
        self.link_text = text
        self._relink(how)
        return ran("ok", how)

    def _begin(self, conf: Conf, uplink_if: str, keys: Any, wait: int) -> Ran[Any]:
        if self.begins:
            out = self.begins.pop(0)
            if isinstance(out, BaseException):
                raise out
            if out.end != "ok":
                return out              # type: ignore[no-any-return]
        self.uplink_backup = (self.uplink, self.env)
        self.lock_held = True
        text = wgconf.from_lines(conf)
        how = "unchanged" if text == self.uplink else "installed"
        self.uplink = text
        self.env = replace(self.env, gateway_pubkey=keys.pub, gateway_prev_pubkey=keys.prev_pub)
        if self.uplink_after == "fresh":
            self._future[UPLINK_IF] = self.epoch() + 5
        return ran("ok", how)

    def _end(self, uplink_if: str, commit: bool, restore: Any = None) -> Ran[Any]:
        if self.ends:
            out = self.ends.pop(0)
            if isinstance(out, BaseException):
                raise out
            self.lock_held = False
            return out                  # type: ignore[no-any-return]
        self.lock_held = False
        backup, self.uplink_backup = self.uplink_backup, None
        if commit:
            return ran("ok", "committed" if backup is not None else "unchanged")
        if backup is not None:
            self.uplink = backup[0]
        if restore is not None:
            self.env = replace(self.env, gateway_pubkey=restore.pub, gateway_prev_pubkey=restore.prev_pub)
        return ran("ok", "reverted" if backup is not None else "unchanged")

    def _join(self, conf: Conf, channel_port: int | None) -> Ran[Any]:
        if self.joins:
            return self.joins.pop(0)    # type: ignore[no-any-return]
        self.link_text = wgconf.from_lines(conf)
        return ran("ok", "linked")

    def _reassert(self) -> Ran[Any]:
        if self.reasserts:
            out = self.reasserts.pop(0)
            if isinstance(out, BaseException):
                raise out
            return out                  # type: ignore[no-any-return]
        return ran("ok", "done")

    def _join_finish(self, channel_port: int | None, extra: GwEnv) -> Started:
        if self.job_running:
            raise refusal("link.gw_join_finish", "busy", "job", "")
        self.job_running = True
        return Started(job=JOB)  # type: ignore[arg-type]

    def _wait(self, id: str, seconds: int) -> Job:
        if self.job_polls > 0:
            self.job_polls -= 1
            self.clock.shift(seconds=seconds)
            return Job(id=id, kind="gwjoin", ran=None)
        self.job_running = False
        return Job(id=id, kind="gwjoin", ran=self.job_ran or ran("ok", "done"))

    def _table(self) -> GwTable:
        return self.tables.pop(0) if self.tables else self.table

    def _policy_put(self, table: int, mark: int, uplink: str) -> GwPolicy:
        put = GwPolicy(rule=not self.policy.rule, route=not self.policy.route)
        self.policy = GwPolicy(rule=True, route=True)
        return put

    def _hs(self, iface: str) -> int | None:
        future = self._future.get(iface)
        if future is not None and self.epoch() >= future:
            del self._future[iface]
            if iface == LINK_IF:
                self.link_hs = future
            else:
                self.uplink_hs = future
        return self.link_hs if iface == LINK_IF else self.uplink_hs

    def _present(self, iface: str) -> bool:
        return self.link_present if iface == LINK_IF else iface == UPLINK_IF and self.uplink is not None

    def _show(self, iface: str) -> tuple[PeerState, ...]:
        if not self._present(iface):
            raise refusal("iface.show", "failed", "no_iface")
        if iface == LINK_IF:
            if self.link_peers != 1:
                return tuple(PeerState(pub=key(0xA0 + i), endpoint=None, allowed=(), handshake=None, rx=0, tx=0,  # type: ignore[arg-type]
                                       keepalive=None) for i in range(self.link_peers))
            return (PeerState(pub=SRV_PUB, endpoint=self.link_live, allowed=(CLIENT, LINK_NET),  # type: ignore[arg-type]
                              handshake=self._hs(iface), rx=self.link_rx, tx=self.link_tx, keepalive=25),)  # type: ignore[arg-type]
        return (PeerState(pub=UPLINK_SRV, endpoint=f"{self.uplink_live}:51820", allowed=("0.0.0.0/0",),  # type: ignore[arg-type]
                          handshake=self._hs(iface), rx=10, tx=20, keepalive=None),)  # type: ignore[arg-type]

    def _handshake(self, iface: str) -> Handshake:
        if not self._present(iface):
            return Handshake(present=False, at=None)
        return Handshake(present=True, at=self._hs(iface))

    def _handshakes(self) -> tuple[PeerSeen, ...]:
        return tuple(PeerSeen(iface=n, pub=p.pub, at=p.handshake)  # type: ignore[arg-type]
                     for n in (LINK_IF, UPLINK_IF) if self._present(n) for p in self._show(n))

    def _names(self) -> tuple[str, ...]:
        return tuple(n for n in (LINK_IF, UPLINK_IF) if self._present(n)) + tuple(self.others)

    def _params(self, iface: str, stage: str = "live") -> Params:
        """Ключ устройства конфига: из `pubs`; линк и стоящий аплинк — `GW_PUB`; конфига нет — как у службы хоста."""
        if iface in self.pubs:
            return Params(pub=self.pubs[iface], port=None, opts=())  # type: ignore[arg-type]
        if iface == LINK_IF or self._present(iface):
            return Params(pub=GW_PUB, port=None, opts=())  # type: ignore[arg-type]
        raise refusal("iface.params", "invalid", "iface")

    def _restart(self, iface: str) -> None:
        self._relink("restarted")

    def _rebind(self, iface: str) -> bool:
        self.rebinds.append(iface)
        return True

    def _peer_set(self, iface: str, pub: str, endpoint: str) -> None:
        self.peer_sets.append((iface, pub, endpoint))
        if iface == LINK_IF:
            self.link_live = endpoint
        elif iface == UPLINK_IF:
            self.uplink_live = endpoint.rsplit(":", 1)[0]

    def _socket(self, purpose: str, addr: str | None = None, port: int | None = None, iface: str | None = None) -> int:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        return sock.detach()           # дескриптор целиком у модуля


__all__ = [
    "ADMIN", "CHANNEL_PORT", "CLIENT", "ENV", "FakeDns", "GH_NETS", "GW_PUB", "JOB", "Killed", "LAN", "LAN6", "LAN_ADDR",
    "LAN_IF", "LINK_ADDR", "LINK_IF", "LINK_KA", "LINK_MOVED", "LINK_NET", "LINK_PRIV", "LINK_PSK", "LINK_TEXT",
    "MOVED_IP", "NAME", "NEW_PUB", "PEER_LAN", "ROUTER", "SECRETS", "SRV_IP", "SRV_PUB", "Scene",
    "TG_NETS", "UNIT", "UPLINK_IF", "UPLINK_NEW", "UPLINK_NEW_PRIV", "UPLINK_PREV", "UPLINK_PRIV", "UPLINK_PUB",
    "UPLINK_SRV", "UPLINK_TEXT", "env_put", "key", "link_conf", "ran", "refusal", "uplink_conf",
    "uplink_text"]
