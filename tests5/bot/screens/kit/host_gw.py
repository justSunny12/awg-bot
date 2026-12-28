"""Модель хоста шлюза для стенда экранов: состояние хоста и ответы службы хоста функциями над ним.

Мир стенда — состояние, а не порядок вызовов: агент шлюза спрашивает службу хоста сколько хочет и в каком хочет
порядке, ответ — из состояния на момент вызова. Обвязка по умолчанию стоит целиком (таблица со всеми цепочками и
наборами, пересылка, юнит с автозапуском, аплинк с политикой «Telegram → аплинк»): такт монитора видит здоровый
шлюз, а сценарий меняет только тот факт, о котором его эталон. Шлюз пары до подключения (`joined=False`) — как
после установщика: обвязка та же, а аплинка и метки выпуска нет до их постановок. Чтение, о котором хост «молчит» (`silent`), —
отказ службы хоста: агент видит «не узнать». Операция, которой нет в ответах, — `Unprogrammed` (провал с её
именем), а не выдуманный ответ.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, fields, replace
from typing import TYPE_CHECKING, Any, Callable

from awgbot.agent.gw.host.probe.marks import GH_RANGES, TG_RANGES
from awgbot.agent.kernel.host import HostRefused
from awgbot.core.dns.model import Upstream
from awgbot.core.fw.model import Forward, GwLanTable, GwLocal, GwPort, GwSet, GwTable
from awgbot.core.host.model import AwgGen, AwgModule, Boot, BootId, CpuTicks, DiskUse, HostPath, Kernels, Metrics
from awgbot.core.host.model import SshdOwner
from awgbot.core.iface.model import Handshake, LinkAddrs, Params, PeerSeen, PeerState
from awgbot.core.lan.model import ListsState, OwnFiles, OwnLists, ResolverBind
from awgbot.core.link.model import Conf, ConfLine, GwEnv, GwState
from awgbot.core.route.model import DefaultRoute, GwPolicy
from awgbot.core.unit.model import UnitState
from awgbot.proto.errors import HostRefusal
from awgbot.proto.types import Addr4, Bytes, IfAddr4, IfName, Moment, Net4, Port, Seconds, WgKey
from tests5.kit.host import FakeHost

from .host_gw_join import JOIN_ANSWERS, GwJoin

if TYPE_CHECKING:
    from .host_wire import Wire

HOST = "pi"                                    # имя хоста эталонов 4.2.0
LINK = "awglink"                               # интерфейс линка до сервера
UPLINK = "awgup"                               # туннель-аплинк к тому же серверу
WAN = "eth0"                                   # интерфейс маршрута по умолчанию (локальная сеть шлюза)
SERVER_IP = "203.0.113.10"                     # адрес сервера в Endpoint линка и аплинка
CLIENTS = "10.8.1.0/24"                        # подсеть пользователей сервера (документом с сервера)
LAN = "192.0.2.0/24"                           # локальная сеть шлюза
ROUTER = "192.0.2.1"
LAN_ADDR = "192.0.2.20"                        # адрес шлюза в локальной сети
GIB, MIB = 1024 ** 3, 1024 ** 2
TIB = 1024 ** 4

# операции службы хоста, на которые модель отвечает (имя «модуль.операция» → метод модели)
ANSWERS: dict[str, str] = {
    "host.boot": "boot", "host.metrics": "metrics", "host.throttled": "throttled", "host.kernels": "kernels",
    "host.awg_module": "awg_module", "host.awg_gen": "awg_gen", "host.sshd_owner": "sshd_owner",
    "host.sshd_listening": "sshd_ports", "host.sshd_effective": "sshd_ports",
    "host.omv_firewall_rules": "omv_rules", "host.smart": "smart",
    "link.gw_state": "gw_state", "link.gw_env": "gw_env", "link.gw_link_get": "gw_link_get",
    "unit.state": "unit_state", "lan.resolver_bind": "resolver_bind",
    "fw.gw_table": "gw_table", "fw.gw_forward": "gw_forward", "fw.gw_local": "gw_local",
    "fw.gw_set_put": "gw_set_put", "fw.gw_local_put": "gw_local_put",
    "route.default_route": "default_route", "route.link_routes": "link_routes", "route.link_routes6": "link_routes6",
    "route.gw_policy": "gw_policy",
    "iface.show": "show", "iface.names": "names", "iface.live_addrs": "live_addrs", "iface.handshake": "handshake",
    "iface.handshakes": "handshakes",
    "iface.params": "params", "iface.addrs_all": "addrs_all",
    "lan.lists_state": "lists_state", "fw.gw_lan_table": "gw_lan_table", "dns.upstreams": "upstreams",
    "dns.mdns_ready": "mdns_ready", "dns.mdns_browse": "mdns_browse",
    "lan.domain_print": "domain_print", "lan.domain_list": "domain_list",
}


def _refusal(op: str, code: str = "failed") -> HostRefused:
    return HostRefused(HostRefusal(op=op, code=code, why="", detail="", path=""))  # type: ignore[arg-type]


@dataclass
class GatewayHost:
    """Состояние хоста шлюза.

    Загрузка — идентификатор и момент. Замер — тики процессора (`cpu_step` — прирост на чтение: загрузку агент
    считает по двум замерам), память, носители (точка монтирования → всего, занято; корень первым), время с
    загрузки, температура SoC и слово питания платы (`board` — одноплатный компьютер со словом питания), блочное
    устройство корня и вердикт SMART по нему (устройства нет — SMART не спрашивается). Выход наружу — удаётся ли
    проба монитора (сети у стенда нет: пробу отвечает модель). Линк —
    поднят ли интерфейс, рукопожатие (секунды эпохи; не было — `None`) и счётчики с подъёма интерфейса. Обвязка —
    пометка устройства у скрипта (постановка аплинка её не меняет: «чужой» или «не помечен» задаёт мир), цепочка `ssh_in` фильтра SSH (её нет — обвязка старого образца), порт sshd и его
    владелец; VPN-транзит — режим локальной сети."""
    moment: Callable[[], str] | None = None     # часы мира строкой хранения
    boot_id: str = "boot-1"
    boot_at: str | None = None                  # не задан — момент первого вопроса (старт роли)
    cpu_busy: int = 70
    cpu_total: int = 1000
    cpu_step: tuple[int, int] = (12, 100)
    ram_total: int | None = 3975 * MIB
    ram_available: int | None = (3975 - 1630) * MIB
    disks: dict[str, tuple[int, int]] = field(default_factory=lambda: {
        "/": (114 * GIB, 26 * GIB), "/srv/data": (int(1.68 * TIB), int(1.08 * TIB)), "/srv/media": (932 * GIB, 0)})
    uptime: int | None = 12 * 86400 + 3 * 3600
    temp_mc: int | None = 48_000
    board: bool = True
    throttle_word: int | None = 0
    root_dev: str | None = None                 # блочное устройство корня
    smart_verdict: str | None = None            # вердикт SMART корня: OK, FAIL; нет вердикта — None
    egress: bool = True                         # проба выхода наружу удаётся
    kernels_total: int = 2
    kernels_missing: tuple[str, ...] = ()
    link_up: bool = True
    link_handshake: int | None = None           # секунды эпохи последнего рукопожатия линка
    link_rx: int = 0                            # счётчики линка с подъёма интерфейса
    link_tx: int = 0
    uplink_handshake: int | None = None
    mark: str = "confirmed"
    lan_mode: bool = False
    stands: str = LAN                           # подсеть, в которой шлюз стоит (маршрут интерфейса по умолчанию)
    resolver_up: bool = True                    # резолвер VPN-транзита запущен
    lan_pkts: int = 0                           # счётчики таблицы локальной сети: из сети наружу, DNS с роутера
    dns_pkts: int = 0
    ssh_port: int = 22
    sshd_up: bool = True                        # sshd запущен
    ssh_chain: bool = True                      # цепочка `ssh_in` в таблице: обвязка нового образца
    sshd_kind: str = ""                         # владелец конфига sshd: пусто — никто (правит бот), `omv`
    # наборы с динамикой таблицы: состав ставит агент (`fw.gw_set_put`), скрипт обвязки создаёт их пустыми
    dyn: dict[str, tuple[str, ...]] = field(default_factory=lambda: dict.fromkeys(
        ("ssh_allow4", "tunnel_ssh4", "server4", "lan4", "lan6"), ()))
    # настройки фильтра входа в `firewall.env` (пишет агент: `fw.gw_local_put`); порт sshd в файле не записан —
    # чтение отдаёт порт, который sshd слушает: файл и sshd согласны, следовать не за чем
    local: GwLocal = field(default_factory=lambda: GwLocal(ssh_filter=False, ssh_allow=()))
    silent: set[str] = field(default_factory=set)   # операции, на которые служба хоста не отвечает
    join: GwJoin = field(default_factory=GwJoin)    # линк и обвязка, поставленные сопряжением
    joined: bool = True                         # шлюз уже подключён: аплинк стоит до стенда
    link_wire: "Wire | None" = None             # провода пары: рукопожатие линка и аплинка читается с них
    uplink_wire: "Wire | None" = None

    def __post_init__(self) -> None:
        self.join.owner = self

    def fake(self) -> FakeHost:
        """Подставная служба хоста, отвечающая из этого состояния."""
        host = FakeHost()
        for op, method in ANSWERS.items():
            host.answer_with(op, self._or_silent(op, getattr(self, method)))
        for op, method in JOIN_ANSWERS.items():
            host.answer_with(op, self._or_silent(op, getattr(self.join, method)))
        return host

    def _or_silent(self, op: str, fn: Callable[..., Any]) -> Callable[..., Any]:
        def answer(*args: Any, **kw: Any) -> Any:
            if op in self.silent:
                raise _refusal(op)
            return fn(*args, **kw)
        return answer

    def _now(self) -> str:
        assert self.moment is not None, "модель хоста без часов мира: настоящих часов у стенда нет"
        return self.moment()

    # ── загрузка, замер, железо ─────────────────────────────────────────────
    def boot(self) -> Boot:
        if self.boot_at is None:
            self.boot_at = self._now()
        return Boot(id=BootId(self.boot_id), at=Moment(self.boot_at))

    def _disk(self, mount: str) -> DiskUse:
        total, used = self.disks[mount]
        return DiskUse(mount=HostPath(mount), total=Bytes(total), used=Bytes(used), avail=Bytes(total - used))

    def metrics(self) -> Metrics:
        """`host.metrics`: носители — корень первым; блочное устройство корня не названо — SMART не спрашивается."""
        mounts = sorted(self.disks, key=lambda m: (m != "/", m))
        root = self._disk("/") if "/" in self.disks else None
        ticks = CpuTicks(busy=self.cpu_busy, total=self.cpu_total)
        self.cpu_busy, self.cpu_total = self.cpu_busy + self.cpu_step[0], self.cpu_total + self.cpu_step[1]
        return Metrics(cpu=ticks,
                       ram_total=None if self.ram_total is None else Bytes(self.ram_total),
                       ram_available=None if self.ram_available is None else Bytes(self.ram_available),
                       root=root, data=root, disks=tuple(self._disk(m) for m in mounts),
                       uptime=None if self.uptime is None else Seconds(self.uptime), root_dev=self.root_dev,
                       soc_temp_mc=self.temp_mc, board=self.board, at=Moment(self._now()))

    def smart(self, dev: str) -> str | None:
        """`host.smart`: вердикт по коду возврата `smartctl -H`; спрашивают только о названном устройстве корня."""
        assert dev == self.root_dev, f"SMART спрошен о {dev}, а корень — {self.root_dev}"
        return self.smart_verdict

    def dial(self, host: str, port: int, timeout: float) -> None:
        """Проба выхода наружу монитора: удаётся или отказ соединения, как у настоящего набора номера."""
        if not self.egress:
            raise ConnectionRefusedError(f"{host}:{port}")

    def throttled(self) -> int | None:
        """`host.throttled`: слово питания прошивки; платы со словом нет — `None`."""
        return self.throttle_word if self.board else None

    def kernels(self) -> Kernels:
        return Kernels(total=self.kernels_total, missing=len(self.kernels_missing),
                       missing_names=self.kernels_missing)

    def awg_module(self) -> AwgModule:
        return AwgModule(version="1.0.20250101", srcversion="0123456789ABCDEF0123456")

    def awg_gen(self) -> AwgGen:
        return AwgGen(applied=2, target=None, module_built="")

    def sshd_owner(self) -> SshdOwner:
        return SshdOwner(kind=self.sshd_kind, port=Port(self.ssh_port), detail="", files=())  # type: ignore[arg-type]

    def sshd_ports(self) -> tuple[Port, ...]:
        """`host.sshd_listening` / `host.sshd_effective`: sshd слушает свой порт (запущен)."""
        return (Port(self.ssh_port),) if self.sshd_up else ()

    def omv_rules(self) -> int:
        """`host.omv_firewall_rules`: своих правил файервола у OMV нет."""
        return 0

    # ── обвязка ─────────────────────────────────────────────────────────────
    def _uplink(self) -> bool:
        """Аплинк стоит: шлюз подключён до стенда либо аплинк поставлен транзакцией."""
        return self.joined or self.join.uplink is not None

    def _link_hs(self) -> int | None:
        return self.link_handshake if self.link_wire is None else self.link_wire.handshake()

    def _uplink_hs(self) -> int | None:
        return self.uplink_handshake if self.uplink_wire is None else self.uplink_wire.handshake()

    def gw_state(self) -> GwState:
        up = self._uplink()
        return GwState(installed=True, applied=True, mark=self.mark, gateway_pubkey=None,  # type: ignore[arg-type]
                       uplink="unchanged" if up else "", uplink_if=IfName(UPLINK) if up else None,
                       lan_mode=self.lan_mode,
                       lan_if=IfName(WAN) if self.lan_mode else None,
                       lan_addr=self.lan_addr if self.lan_mode else None, lan_fail="",
                       ssh_port=Port(self.ssh_port), ssh_filter=False, router=Addr4(ROUTER))

    def gw_env(self) -> GwEnv:
        """`link.gw_env`: параметры юнита обвязки; записанное `gw_env_put` и сопряжением — поверх стоявших."""
        return self.join.env_over(GwEnv(
            client_subnet=Net4(CLIENTS), link_if=IfName(LINK), admin_ips=(), lan_mode=self.lan_mode,
            lan_subnets=(Net4(LAN),) if self.lan_mode else (), resolver=None, peer_lan_nets=()))

    def gw_link_get(self, kind: str) -> Conf | None:
        """`link.gw_link_get`: поставленное на стенде; иначе стоявшее до стенда. У шлюза пары до подключения нет ни
        линка, ни аплинка: установщик шлюза конфигов линка не кладёт — линк ставит команда подключения, аплинк —
        первый документ сервера."""
        joined = self.join.link_get(kind)
        if joined is not None:
            return joined  # type: ignore[no-any-return]
        if not self.joined:
            return None
        port = 51820 if kind == "link" else 51821
        return Conf(kind=kind, lines=(  # type: ignore[arg-type]
            ConfLine(section="Interface", index=0, key="Address", value="10.9.0.2/30"),
            ConfLine(section="Peer", index=0, key="PublicKey", value=_key(5 if kind == "link" else 6)),
            ConfLine(section="Peer", index=0, key="Endpoint", value=f"{SERVER_IP}:{port}"),
            ConfLine(section="Peer", index=0, key="AllowedIPs", value="10.9.0.1/32")), stamp="1")

    def unit_state(self, name: str) -> UnitState:
        """`unit.state`: юнит обвязки запущен с автозапуском."""
        return UnitState(active="active", file_state="enabled", result="success")

    def resolver_bind(self) -> ResolverBind:
        """`lan.resolver_bind`: свой резолвер VPN-транзита держит 127.0.0.1 и адрес шлюза; лежит — не запущен."""
        if not self.resolver_up:
            return ResolverBind(active=False, own=(), foreign=(), up_s=None)
        return ResolverBind(active=True, own=(Addr4("127.0.0.1"), self.lan_addr), foreign=(), up_s=None)

    def gw_table(self) -> GwTable:
        """`fw.gw_table`: таблица `awg_gw_guard` со всеми цепочками и наборами скрипта обвязки."""
        chains = ("input", "tunnel_in", "forward", "postrouting", "output") + (("ssh_in",) if self.ssh_chain else ())
        sets = (GwSet(name="tunnel_nets4", elems=(CLIENTS,)), GwSet(name="tg_nets4", elems=tuple(TG_RANGES)),
                GwSet(name="gh_nets4", elems=tuple(GH_RANGES)),
                *(GwSet(name=name, elems=elems) for name, elems in self.dyn.items()))
        return GwTable(present=True, sets=sets, chains=chains, masq_ifaces=(IfName(UPLINK), IfName(WAN)),
                       router_masq=(), ssh_ports=(GwPort(chain="input", port=self.ssh_port),))

    def gw_set_put(self, name: str, elems: tuple[str, ...]) -> bool:
        """`fw.gw_set_put`: состав набора с динамикой; тот же — «не изменилось»."""
        assert name in self.dyn, f"набора {name} скрипт обвязки не ставит"
        changed, self.dyn[name] = self.dyn[name] != tuple(elems), tuple(elems)
        return changed

    def gw_forward(self) -> Forward:
        return Forward(policy="ACCEPT", accepts=(), ip_forward=True)

    def gw_local(self) -> GwLocal:
        port = self.local.ssh_port
        return replace(self.local, ssh_port=Port(self.ssh_port) if port is None else port)

    def gw_local_put(self, patch: GwLocal) -> bool:
        """`fw.gw_local_put`: названные поля правки (`None` — не трогать); то же содержимое — «не изменилось»."""
        named = {f.name: v for f in fields(patch) if (v := getattr(patch, f.name)) is not None}
        new = replace(self.local, **named)
        changed, self.local = new != self.local, new
        return changed

    def default_route(self) -> DefaultRoute:
        return DefaultRoute(present=True, dev=IfName(WAN), via=Addr4(ROUTER))

    def link_routes(self, dev: str) -> tuple[Net4, ...]:
        return (Net4(self.stands),) if dev == WAN else ()

    def link_routes6(self, dev: str) -> tuple[str, ...]:
        return ()

    def gw_policy(self, table: int, mark: int, uplink: str) -> GwPolicy:
        return GwPolicy(rule=True, route=True)

    # ── VPN-транзит ─────────────────────────────────────────────────────────
    def lists_state(self) -> ListsState:
        """`lan.lists_state`: списки загружены помощником при старте роли."""
        return ListsState(updated_at=Moment(self.boot_at or self._now()), domains=120, nets=40, ok=True, source=None,
                          own_vpn=0, own_ru=0, own_sync=True, lists_helper=True)

    def domain_print(self) -> OwnFiles:
        """`lan.domain_print`: файлы своих списков кладёт обвязка VPN-транзита пустыми; транзит выключен — файлов
        нет. Отпечаток — тем же способом, что у службы хоста (sha256 обоих файлов, «-» на месте отсутствующего)."""
        h = hashlib.sha256()
        for _name in ("vpn", "ru"):
            h.update(b"" if self.lan_mode else b"-")
            h.update(b"\0")
        return OwnFiles(digest=h.hexdigest(), vpn=self.lan_mode, ru=self.lan_mode)

    def domain_list(self) -> OwnLists:
        """`lan.domain_list`: своих списков в файлах нет."""
        return OwnLists(vpn=(), ru=())

    def gw_lan_table(self) -> GwLanTable:
        return GwLanTable(present=self.lan_mode, sets=(), chains=("prerouting",) if self.lan_mode else (),
                          lan_pkts=self.lan_pkts, dns_pkts=self.dns_pkts)

    def upstreams(self) -> tuple[Upstream, ...]:
        """`dns.upstreams`: апстрим резолвера через аплинк отвечает на всё."""
        return (Upstream(addr=Addr4("10.8.1.1"), port=Port(53), sent=10, failed=0),)

    def mdns_ready(self) -> bool:
        """`dns.mdns_ready`: обзор mDNS есть (SMB своей сети видно)."""
        return True

    def mdns_browse(self, service: str) -> tuple[Any, ...]:
        """`dns.mdns_browse`: в локальной сети шлюза никто не объявляет SMB."""
        return ()

    # ── интерфейсы ──────────────────────────────────────────────────────────
    def names(self) -> tuple[IfName, ...]:
        uplink = (IfName(UPLINK),) if self._uplink() else ()
        return ((IfName(LINK),) if self.link_up else ()) + uplink

    def show(self, iface: str) -> tuple[PeerState, ...]:
        """`iface.show`: интерфейса в ядре нет — отказ `failed`, как у настоящей службы."""
        if (iface == LINK and not self.link_up) or (iface == UPLINK and not self._uplink()):
            raise _refusal("iface.show")
        if iface == LINK:
            return (PeerState(pub=WgKey(_key(5)), endpoint=f"{SERVER_IP}:51820", allowed=(Net4("10.9.0.1/32"),),
                              handshake=self._link_hs(), rx=Bytes(self.link_rx), tx=Bytes(self.link_tx),
                              keepalive=25),)
        return (PeerState(pub=WgKey(_key(6)), endpoint=f"{SERVER_IP}:51821", allowed=(Net4("0.0.0.0/0"),),
                          handshake=self._uplink_hs(), rx=Bytes(0), tx=Bytes(0), keepalive=25),)

    @property
    def lan_addr(self) -> Addr4:
        """Адрес шлюза в локальной сети: та же последняя часть в любой подсети стенда."""
        return Addr4(self.stands.replace(".0/24", LAN_ADDR[LAN_ADDR.rindex("."):]))

    def addrs_all(self) -> tuple[LinkAddrs, ...]:
        return (LinkAddrs(name=IfName(WAN), addrs=(IfAddr4(f"{self.lan_addr}/24"),)),
                LinkAddrs(name=IfName(LINK), addrs=self.live_addrs(LINK)))

    def live_addrs(self, iface: str) -> tuple[IfAddr4, ...]:
        return (IfAddr4("10.9.0.2/30"),) if iface == LINK else (IfAddr4("10.9.1.2/30"),)

    def handshake(self, iface: str) -> Handshake:
        """`iface.handshake`: у пары — с провода; аплинка нет — интерфейса в ядре нет."""
        if iface == LINK:
            return Handshake(present=True, at=self._link_hs())
        up = self._uplink()
        return Handshake(present=up, at=self._uplink_hs() if up else None)

    def handshakes(self) -> tuple[PeerSeen, ...]:
        return tuple(PeerSeen(iface=n, pub=p.pub, at=p.handshake) for n in self.names() for p in self.show(n))

    def params(self, iface: str, stage: str = "live") -> Params:
        """`iface.params`: ключ устройства конфига линка или аплинка; конфига с другим именем нет — `invalid`, как у
        настоящей службы (первый аплинк ставится под именем по умолчанию, которого ещё нет)."""
        if iface not in (LINK, UPLINK):
            raise _refusal("iface.params", "invalid")
        return Params(pub=WgKey(_key(7 if iface == UPLINK else 8)), port=None, opts=())


def _key(n: int) -> str:
    """Заглушка ключа WireGuard по номеру: форма ключа (base64 от 32 байт), значение — не секрет."""
    import base64
    return base64.b64encode(bytes([n % 256]) * 32).decode()


__all__ = ["ANSWERS", "GatewayHost", "HOST", "LINK", "SERVER_IP", "UPLINK", "WAN"]
