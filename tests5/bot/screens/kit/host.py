"""Модель хоста сервера для стенда экранов: состояние хоста и ответы службы хоста функциями над ним.

Мир стенда — состояние, а не порядок вызовов: агент спрашивает службу хоста сколько хочет и в каком хочет
порядке, ответ — из состояния на момент вызова. Операции, которые сценарии не зовут, не заданы: такой вызов —
`Unprogrammed` с именем операции (провал), а не выдуманный ответ.

Отвечаются только операции, которые зовут сценарии стенда; список растёт вместе со сценариями разделов.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from typing import Any, Callable, cast

from awgbot.core.host.model import Boot, BootId, CpuTicks, DiskUse, HostPath, Metrics
from awgbot.core.iface.model import ConfHead, Handshake, Params, Peer, PeerState
from awgbot.core.dns.model import UsersDns
from awgbot.core.fw.model import DropImage, HostSpec
from awgbot.core.job.model import Job, JobHow, JobId, JobKind, Started
from awgbot.core.model import Ran
from awgbot.core.route.model import Facts, HostParams, Provisioned, State, SubnetRoute
from awgbot.proto.types import Addr4, Applied, Bytes, IfAddr4, IfName, Moment, Net4, Port, Seconds, WgKey, WgPriv
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import HostRefusal
from tests5.kit.host import FakeHost

from .host_acct import ACCT_ANSWERS, AcctHost
from .host_ifaces import IFACES_ANSWERS, IfacesHost
from .host_link import LINK_ANSWERS, LinkHost
from .host_route import ROUTE_ANSWERS, PolicyHost

IFACE = "awg0"                                 # интерфейс сервера эталонов (`config.AWG_INTERFACE` 4.2.0)
SUBNET = "10.8.1"                              # подсеть пользователей эталонов
PORT = 51820                                   # порт интерфейса сервера

# операции службы хоста, на которые модель отвечает (имя «модуль.операция» → метод модели)
ANSWERS: dict[str, str] = {
    "host.metrics": "metrics", "host.boot": "boot",
    "iface.params": "params", "iface.psk": "psk", "iface.show": "show", "iface.peer_put": "peer_put",
    "iface.peer_del": "peer_del",
    "iface.addrs": "addrs", "iface.allowed": "allowed",
    "fw.drop_put": "drop_put", "fw.drop_get": "drop_get",
    "route.host_put": "route_host_put", "route.provision": "route_provision",
    "route.provision_result": "route_provision_result", "job.wait": "job_wait",
    "route.facts": "route_facts", "route.state": "route_state", "route.hooks_put": "route_hooks_put",
    "route.rules_put": "route_rules_put", "route.domains_put": "route_domains_put",
    "route.dst_ensure": "route_dst_ensure", "route.src_put": "route_src_put", "route.set_del": "route_set_del",
     "fw.host_accepted": "fw_accepted", "iface.names": "names", "iface.handshake": "handshake",
    "iface.live_addrs": "live_addrs",
}


def _key(n: int) -> str:
    """Заглушка ключа WireGuard по номеру: форма ключа (base64 от 32 байт), значение — не секрет."""
    return base64.b64encode(bytes([n % 256]) * 32).decode()


@dataclass
class Live:
    """Пир интерфейса в ядре: адрес, счётчики и последнее рукопожатие (секунды эпохи; не было — нет)."""
    psk: str | None
    address: str
    rx: int = 0
    tx: int = 0
    handshake: int | None = None


@dataclass
class ServerHost:
    """Состояние хоста сервера: замер — тики процессора, память, носители (точка монтирования → всего, занято) и
    время с загрузки; интерфейс AWG — поднят ли он в ядре и его пиры; принятый список закрытых адресов."""
    cpu_busy: int = 70                          # тики процессора с загрузки: загрузку агент считает по двум замерам
    cpu_total: int = 1000
    cpu_step: tuple[int, int] = (0, 0)          # прирост тиков (занято, всего) на каждое чтение: агент без такта
                                                # мерит загрузку двумя чтениями подряд
    ram_total: int | None = 2 * 2 ** 30         # None — не прочиталось
    ram_available: int | None = 1536 * 2 ** 20
    disks: dict[str, tuple[int, int]] = field(default_factory=lambda: {"/": (40 * 2 ** 30, 8 * 2 ** 30)})
    uptime: int | None = 3 * 86400              # секунды с загрузки
    moment: Callable[[], str] | None = None     # часы мира строкой хранения: момент замера
    boot_id: str = "boot-1"                     # идентификатор загрузки ядра: другой — хост перезагружался
    boot_at: str | None = None                  # момент загрузки; не задан — момент первого вопроса (старт роли)
    up: bool = True                             # интерфейс AWG поднят в ядре
    peers: dict[str, Live] = field(default_factory=dict)   # открытый ключ → пир
    stuck: set[str] = field(default_factory=set)            # адреса, чей пир служба хоста снять не может
    drop: tuple[str, ...] = ()
    drop_gen: int = 0
    route: HostParams | None = None             # значения обвязки доступа через шлюзы, принятые хостом
    jobs: dict[str, str] = field(default_factory=dict)     # номер задания → вид; все кончаются удачно сразу
    hooks: tuple[str, ...] = ()                 # подсети, чей трафик заходит в маркировку: пусто — выключена
    sets: dict[str, tuple[str, ...]] = field(default_factory=dict)   # наборы транзита: имя → адреса источника
    rules: tuple[Any, ...] = ()                 # правила маркировки
    domains: tuple[Any, ...] = ()               # списки доменов наборов назначения
    links: LinkHost = field(default_factory=LinkHost)   # линки слотов и замок установки
    policy: PolicyHost = field(default_factory=PolicyHost)   # таблицы слотов и таблица адресов в туннеле
    acct: AcctHost = field(default_factory=AcctHost)          # таблица учёта трафика через шлюзы
    ifaces: IfacesHost = field(default_factory=IfacesHost)    # интерфейсы сервера сверх основного (переезд)
    dnsmasq: bool = True                        # резолвер обвязки доступа через шлюзы стоит (факт самопроверки)

    def fake(self) -> FakeHost:
        """Подставная служба хоста, отвечающая из этого состояния."""
        host = FakeHost()
        for op, method in ANSWERS.items():
            host.answer_with(op, getattr(self, method))
        for op, method in LINK_ANSWERS.items():
            # конфиги каталога AWG — общий ответ: линки слотов и интерфейсы под переезд лежат в одном каталоге
            host.answer_with(op, self.heads if op == "iface.heads" else getattr(self.links, method))
        for op, method in ROUTE_ANSWERS.items():
            host.answer_with(op, getattr(self.policy, method))
        for op, method in ACCT_ANSWERS.items():
            host.answer_with(op, getattr(self.acct, method))
        for op, method in IFACES_ANSWERS.items():
            host.answer_with(op, getattr(self.ifaces, method))
        self.ifaces.jobs = self.jobs                # номера заданий службы хоста одни на все виды
        self.policy.link_up = lambda link: link in self.links.link_names()
        self.policy.through = self.links.through
        self.links.server = ConfHead(name=IfName(IFACE), port=PORT, table_off=False, joining=False,
                                     addrs=(f"{SUBNET}.1/24",))
        return host

    def peer_of(self, address: str) -> Live:
        """Пир по адресу в туннеле — миру: счётчики и рукопожатие устройства (и двойника на втором интерфейсе)."""
        found = [p for p in self.peers.values() if p.address == address] or [self.ifaces.peer_of(address)]
        assert found[0] is not None, f"пира с адресом {address} в модели хоста нет"
        return found[0]

    def _peers(self, iface: str) -> dict[str, Live]:
        """Пиры интерфейса по имени: основного или заведённого сверх него."""
        if iface == IFACE:
            return self.peers
        assert iface in self.ifaces, f"интерфейса {iface} в модели хоста нет"
        return self.ifaces.ifaces[iface].peers

    def heads(self) -> tuple[ConfHead, ...]:
        """`iface.heads`: конфиги каталога AWG — интерфейс сервера, линки слотов и интерфейсы под переезд."""
        return tuple(sorted(self.links.heads() + self.ifaces.heads(), key=lambda h: str(h.name)))

    # ── ответы ──────────────────────────────────────────────────────────────
    def _disk(self, mount: str) -> DiskUse:
        total, used = self.disks[mount]
        return DiskUse(mount=HostPath(mount), total=Bytes(total), used=Bytes(used), avail=Bytes(total - used))

    def metrics(self) -> Metrics:
        """`host.metrics`: носители — корень первым; датчика температуры и платы со словом питания нет."""
        mounts = sorted(self.disks, key=lambda m: (m != "/", m))
        root = self._disk("/") if "/" in self.disks else None
        assert self.moment is not None, "модель хоста без часов мира: настоящих часов у стенда нет"
        ticks = CpuTicks(busy=self.cpu_busy, total=self.cpu_total)
        self.cpu_busy, self.cpu_total = self.cpu_busy + self.cpu_step[0], self.cpu_total + self.cpu_step[1]
        return Metrics(cpu=ticks,
                       ram_total=None if self.ram_total is None else Bytes(self.ram_total),
                       ram_available=None if self.ram_available is None else Bytes(self.ram_available),
                       root=root, data=root, disks=tuple(self._disk(m) for m in mounts),
                       uptime=None if self.uptime is None else Seconds(self.uptime), root_dev=None,
                       soc_temp_mc=None, board=False, at=Moment(self.moment()))

    def boot(self) -> Boot:
        """`host.boot`: загрузка хоста. Момент — один на загрузку: заданный или первый вопрос (шаг старта роли
        при часах `T0`), а не «сейчас» каждого вопроса — иначе загрузка ехала бы вместе с часами мира."""
        if self.boot_at is None:
            assert self.moment is not None, "модель хоста без часов мира: настоящих часов у стенда нет"
            self.boot_at = self.moment()
        return Boot(id=BootId(self.boot_id), at=Moment(self.boot_at))

    def params(self, iface: str, stage: str = "live") -> Params:
        """`iface.params`: ключ и порт интерфейса сервера; параметров протокола в эталонах нет."""
        if iface in self.ifaces:
            return self.ifaces.params(iface)
        assert iface == IFACE, iface
        return Params(pub=WgKey(_key(1)), port=None, opts=())

    def psk(self) -> WgPriv:
        return WgPriv(_key(2))

    def addrs(self, iface: str) -> tuple[str, ...]:
        if iface in self.ifaces:
            return self.ifaces.addrs(iface)
        assert iface == IFACE, iface
        return (f"{SUBNET}.1/24",)

    def allowed(self, iface: str) -> tuple[str, ...]:
        return tuple(f"{p.address}/32" for p in self._peers(iface).values())

    def names(self) -> tuple[IfName, ...]:
        """`iface.names`: интерфейс сервера (если поднят), интерфейсы под переезд и поднятые линки слотов."""
        return ((IfName(IFACE),) if self.up else ()) + self.ifaces.names() + self.links.link_names()

    def handshake(self, iface: str) -> Handshake:
        if iface in self.ifaces:
            return self.ifaces.handshake(iface)
        if iface != IFACE:
            return self.links.link_handshake(iface)
        seen = [p.handshake for p in self.peers.values() if p.handshake is not None]
        return Handshake(present=self.up, at=max(seen) if seen else None)

    def live_addrs(self, iface: str) -> tuple[IfAddr4, ...]:
        if iface in self.ifaces:
            return self.ifaces.live_addrs(iface)
        if iface != IFACE:
            return self.links.link_addrs(iface)
        return (IfAddr4(f"{SUBNET}.1/24"),) if self.up else ()

    def show(self, iface: str) -> tuple[PeerState, ...]:
        """`iface.show`: пиры со слов ядра; интерфейс опущен — отказ, как у настоящей службы."""
        if iface in self.links.slots:
            return self.links.link_show(iface)
        if iface in self.ifaces:
            return self.ifaces.show(iface)
        assert iface == IFACE, iface
        if not self.up:                         # интерфейса в ядре нет — `failed` без ключей
            raise HostRefused(HostRefusal(op="iface.show", code="failed", why="", detail="", path=""))
        return tuple(PeerState(pub=WgKey(pub), endpoint=None, allowed=(Net4(f"{p.address}/32"),),
                               handshake=p.handshake, rx=Bytes(p.rx), tx=Bytes(p.tx), keepalive=None)
                     for pub, p in self.peers.items())

    def peer_put(self, iface: str, peer: Peer) -> bool:
        peers = self._peers(iface)
        if peer.pub in peers:
            return False
        (net,) = peer.ips
        peers[peer.pub] = Live(psk=peer.psk, address=net.split("/")[0])
        return True

    def peer_del(self, iface: str, pub: str) -> bool:
        """`iface.peer_del`: устройство снято — пира в ядре больше нет; адрес из `stuck` — отказ, пир остаётся."""
        live = self._peers(iface).get(pub)
        if live is not None and live.address in self.stuck:
            raise HostRefused(HostRefusal(op="iface.peer_del", code="failed", why="", detail="", path=""))
        return self._peers(iface).pop(pub, None) is not None

    def drop_put(self, addrs: tuple[Addr4, ...], gen: int) -> Applied:
        changed = tuple(addrs) != self.drop
        self.drop, self.drop_gen = tuple(addrs), max(gen, self.drop_gen)
        return Applied(changed=changed, gen=self.drop_gen)

    def drop_get(self) -> DropImage:
        return DropImage(gen=self.drop_gen, addrs=tuple(Addr4(a) for a in self.drop))

    def route_host_put(self, params: HostParams) -> bool:
        """`route.host_put`: тот же образ хост не трогает — «изменилось» только у нового."""
        changed, self.route = params != self.route, params
        return changed

    def route_provision(self, keepalive: str) -> Started:
        """`route.provision`: задание развёртывания обвязки; шаги на хосте у стенда не идут — исход готов сразу."""
        job = JobId(f"{len(self.jobs) + 1:016x}")
        self.jobs[job] = "routeprov"
        return Started(job=job)

    def job_wait(self, id: str, seconds: int) -> Job:
        """`job.wait`: задания модели кончаются сразу удачно — исход своего вида (подъём интерфейса — «создан»)."""
        assert id in self.jobs, f"задания {id} модель хоста не ставила"
        kind = cast(JobKind, self.jobs[id])
        how: JobHow = "created" if kind == "ifdefine" else "done"
        return Job(id=JobId(id), kind=kind, ran=Ran(end="ok", how=how))

    def route_provision_result(self, job: str) -> Provisioned:
        """Все шаги развёртывания прошли: шага остановки нет, исход последнего — «сделано»."""
        assert self.jobs.get(job) == "routeprov", job
        return Provisioned(step=None, ran=Ran(end="ok", how="done"))

    def route_facts(self, link: str | None, subnets: tuple[str, ...]) -> Facts:
        """`route.facts`: обвязка развёрнута — всё на месте (кроме резолвера, если мир его снял), подсети
        пользователей идут в интерфейс сервера; до развёртывания значений обвязки хост не видел — линка нет."""
        routes = tuple(SubnetRoute(present=True, dev=IfName(IFACE), via=None, text=f"{n} dev {IFACE}") for n in subnets)
        return Facts(ip=True, dnsmasq=self.dnsmasq, dnsmasq_version="2.90" if self.dnsmasq else "",
                     nftset=True, resolver_unit=True,
                     link=None if link is None else "routeprov" in self.jobs.values(), subnets=routes)

    def route_state(self) -> State:
        """`route.state`: таблица транзита стоит, наборов и правил в ней ещё нет; подрезка MSS — поставленная."""
        return State(table=True, sets=(), rules=0, hooks=tuple(Net4(n) for n in self.hooks),
                     clamps=tuple(IfName(c) for c in self.policy.clamps))

    def route_rules_put(self, rules: tuple[Any, ...], mark: int) -> bool:
        changed, self.rules = tuple(rules) != self.rules, tuple(rules)
        return changed

    def route_domains_put(self, lists: tuple[Any, ...]) -> bool:
        changed, self.domains = tuple(lists) != self.domains, tuple(lists)
        return changed

    def route_dst_ensure(self, name: str) -> bool:
        fresh = name not in self.sets
        self.sets.setdefault(name, ())
        return fresh

    def route_src_put(self, name: str, addrs: tuple[str, ...]) -> bool:
        changed, self.sets[name] = self.sets.get(name) != tuple(addrs), tuple(addrs)
        return changed

    def route_set_del(self, name: str) -> bool:
        return self.sets.pop(name, None) is not None

    def route_hooks_put(self, subnets: tuple[str, ...]) -> bool:
        """`route.hooks_put`: рубильник маркировки (выключатель доступа через шлюзы)."""
        changed, self.hooks = tuple(subnets) != self.hooks, tuple(subnets)
        return changed

    def fw_accepted(self) -> HostSpec:
        """`fw.host_accepted`: принятая таблица с маскарадом подсети пользователей."""
        return HostSpec(ssh_port=Port(22), tunnel_nets4=(Net4(f"{SUBNET}.0/24"),), tunnel_ifs=(IfName(IFACE),))

    def users_state(self) -> UsersDns:
        """`dns.users_state`: резолвера пользователей на сервере нет. Отвечает только после старта роли (ответ
        подключает пара, `answer_after_start`): шаги старта резолвера у стендов одной роли идут без ответа, как
        и прежде, а слотам сопряжения факт нужен."""
        return UsersDns(installed=False, listen=(), active=None)



# операции, на которые модель отвечает только после старта роли: шаги старта, которые их зовут, у стендов одной
# роли числятся непрошедшими (`agent.STARTS_UNMODELED`), а ответ на старте сменил бы то, что эти шаги шлют миру
AFTER_START: dict[str, str] = {"dns.users_state": "users_state"}


__all__ = ["AFTER_START", "ANSWERS", "IFACE", "Live", "SUBNET", "ServerHost"]
