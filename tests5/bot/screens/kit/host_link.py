"""Линки слотов в модели хоста сервера: ключи обеих сторон, конфиги, подъём и рукопожатия.

Сопряжение и смена ключей идут через агента: служба хоста стенда только кладёт новые ключи туда, куда их положил бы
скрипт поставки, и отдаёт шлюзовую сторону строками. Ключи — заглушки формы ключа (base64 от 32 байт) со сквозным
номером: значение не секрет, а повтор номера сразу виден как «та же пара ключей».
"""
from __future__ import annotations

import base64
import ipaddress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from awgbot.core.fw.model import HostPut, HostSpec, HostState, SetLive
from awgbot.core.dns.model import AdminDns
from awgbot.core.host.model import Rivals, SshdOwner
from awgbot.core.iface.model import ConfHead, Handshake, PeerState
from awgbot.core.link.model import Conf, ConfLine, SlotLink, SlotPing
from awgbot.core.model import Ran
from awgbot.core.unit.model import UnitState
from awgbot.core.update.model import UpdateState
from awgbot.proto.types import Bytes, IfAddr4, IfName, Net4, Port, WgKey

if TYPE_CHECKING:
    from .host_wire import Wire

ENDPOINT = "203.0.113.10"                      # адрес сервера в Endpoint шлюзовой стороны (тот же, что у модели шлюза)
KEEPALIVE = "25"
WAN = "eth0"                                   # внешний интерфейс сервера
SSH_PORT = 22
# базовая обфускация линка (едет в токене подключения); значения — в пределах полей токена
OBF = (("Jc", "4"), ("Jmin", "40"), ("Jmax", "70"), ("S1", "15"), ("S2", "25"), ("S3", "0"), ("S4", "0"),
       ("H1", "100000001-100000100"), ("H2", "200000001-200000100"), ("H3", "300000001-300000100"),
       ("H4", "400000001-400000100"))


def wg_key(n: int) -> str:
    """Заглушка ключа WireGuard по номеру."""
    return base64.b64encode(bytes([n % 256]) * 32).decode()


def _hosts(net: str) -> tuple[str, str]:
    """Адреса сторон линка: сервер — первый адрес /30, шлюз — второй."""
    first, second = list(ipaddress.ip_network(net, strict=False).hosts())[:2]
    return str(first), str(second)


@dataclass
class Keys:
    """Пара сторон линка: закрытые ключи сервера и шлюза (открытые выводятся тем же номером)."""
    srv: int
    gw: int


@dataclass
class SlotState:
    """Линк слота на сервере: заявленные параметры, живые ключи, новые ключи до смены, отложенные при замене."""
    link: SlotLink
    live: Keys
    stamp: str = ""
    next: Keys | None = None
    prev: Keys | None = None
    up: bool = True
    handshake: int | None = None              # последнее рукопожатие шлюза по линку (секунды эпохи); не было — нет;
                                              # у линка с проводом читается с провода
    rx: int = 0
    tx: int = 0


@dataclass
class LinkHost:
    """Линки слотов сервера и занятость установки (замок обновления)."""
    slots: dict[str, SlotState] = field(default_factory=dict)
    installing: bool = False
    pong_ms: int = 4                           # медиана пинга шлюза по живому линку
    server: ConfHead | None = None             # открытое конфига интерфейса сервера (ставит модель хоста)
    fw: HostSpec | None = None                 # принятая таблица файервола хоста (карантин сопряжения в ней)
    wires: dict[str, "Wire"] = field(default_factory=dict)   # провода до шлюзов по имени линка слота
    _n: int = 100

    def _kick(self, iface: str) -> None:
        """Линк слота перезапущен (поставлен, сменил живые ключи, снят): провод решает о рукопожатии заново."""
        wire = self.wires.get(iface)
        if wire is not None:
            wire.kick()

    def _handshake(self, iface: str, st: SlotState) -> int | None:
        wire = self.wires.get(iface)
        return st.handshake if wire is None else wire.handshake()

    def _pair(self) -> Keys:
        self._n += 2
        return Keys(self._n, self._n + 1)

    def side(self, st: SlotState, keys: Keys) -> Conf:
        """Шлюзовая сторона линка строками вида `link`: закрытый ключ шлюза, адрес, ключ и Endpoint сервера."""
        srv, gw = _hosts(st.link.net)
        allowed = [f"{srv}/32", *([st.link.client_subnet] if st.link.client_subnet else []), *st.link.peer_lan_nets]
        return Conf(kind="link", stamp=st.stamp, lines=(
            ConfLine(section="Interface", index=0, key="PrivateKey", value=wg_key(keys.gw)),
            ConfLine(section="Interface", index=0, key="Address", value=f"{gw}/30"),
            *(ConfLine(section="Interface", index=0, key=k, value=v) for k, v in OBF),
            ConfLine(section="Peer", index=0, key="PublicKey", value=wg_key(keys.srv)),
            ConfLine(section="Peer", index=0, key="Endpoint",
                     value=f"{st.link.endpoint_host or ENDPOINT}:{st.link.port}"),
            ConfLine(section="Peer", index=0, key="AllowedIPs", value=", ".join(allowed)),
            ConfLine(section="Peer", index=0, key="PersistentKeepalive", value=st.link.keepalive or KEEPALIVE)))

    # ── ответы ──────────────────────────────────────────────────────────────
    def update_state(self) -> UpdateState:
        return UpdateState(busy=self.installing)

    def slot_join(self, link: SlotLink, step: str, join: str | None = None, replace: bool = False) -> Ran[str]:
        st = self.slots.get(link.iface)
        if step == "stage":
            if st is not None and replace:
                st.prev = st.live
            keys = self._pair()
            self.slots[link.iface] = SlotState(link=link, live=keys, stamp=join or "",
                                               prev=st.prev if st is not None and replace else None)
            self._kick(link.iface)
            return Ran(end="ok", how="staged")
        if step == "revert":
            if st is None or st.prev is None:
                return Ran(end="ok", how="nothing")
            st.live, st.prev = st.prev, None
            self._kick(link.iface)
            return Ran(end="ok", how="reverted")
        if st is not None:
            st.prev = None
        return Ran(end="ok", how="dropped")

    def slot_rekey(self, link: SlotLink, step: str, i1: str | None = None) -> Ran[str]:
        st = self.slots[link.iface]
        if step == "stage":
            st.next = self._pair()
            return Ran(end="ok", how="staged")
        if step == "commit":
            if st.next is None:
                return Ran(end="refused", why="no_next")
            st.prev, st.live, st.next, st.stamp = st.live, st.next, None, ""
            self._kick(link.iface)
            return Ran(end="ok", how="committed")
        if step == "revert":
            st.next = None
            if st.prev is not None:
                st.live, st.prev = st.prev, None
                self._kick(link.iface)
            return Ran(end="ok", how="reverted")
        st.next = st.prev = None
        return Ran(end="ok", how="dropped")

    def slot_put(self, link: SlotLink, step: str) -> Ran[str]:
        st = self.slots.get(link.iface)
        if st is None:
            return Ran(end="refused", why="no_conf")
        st.link, st.up = link, True
        self._kick(link.iface)
        return Ran(end="ok", how="done")

    def slot_reset(self, link: SlotLink) -> Ran[str]:
        st = self.slots.get(link.iface)
        self.slots[link.iface] = SlotState(link=link, live=self._pair(), stamp=st.stamp if st else "")
        self._kick(link.iface)
        return Ran(end="ok", how="done")

    def slot_rollback(self, link: SlotLink) -> Ran[str]:
        self.slots.pop(link.iface, None)
        self._kick(link.iface)
        return Ran(end="ok", how="done")

    def slot_side(self, iface: str, stage: str = "live") -> Conf:
        st = self.slots[iface]
        keys = st.live if stage == "live" else st.next
        assert keys is not None, f"новых ключей линка {iface} нет"
        return self.side(st, keys)

    def slot_ping(self, iface: str, count: int = 3) -> SlotPing:
        st = self.slots.get(iface)
        return SlotPing(ms=self.pong_ms if st is not None and st.up else None)

    def heads(self) -> tuple[ConfHead, ...]:
        """`iface.heads`: конфиги каталога AWG по имени — интерфейс сервера и линки слотов."""
        out = [] if self.server is None else [self.server]
        for name, st in self.slots.items():
            srv, _gw = _hosts(st.link.net)
            out.append(ConfHead(name=IfName(name), port=int(st.link.port), table_off=True, joining=bool(st.stamp),
                                addrs=(f"{srv}/30",)))
        return tuple(sorted(out, key=lambda h: str(h.name)))

    def through(self, iface: str) -> bool:
        """Трафик наружу через линк слота проходит: линк поднят, а провод до шлюза (если он есть) цел и парен."""
        st = self.slots.get(iface)
        if st is None or not st.up:
            return False
        wire = self.wires.get(iface)
        return wire is None or wire.through()

    def link_names(self) -> tuple[IfName, ...]:
        return tuple(IfName(n) for n, st in sorted(self.slots.items()) if st.up)

    def link_show(self, iface: str) -> tuple[PeerState, ...]:
        st = self.slots[iface]
        _srv, gw = _hosts(st.link.net)
        return (PeerState(pub=WgKey(wg_key(st.live.gw)), endpoint=None, allowed=(Net4(f"{gw}/32"),),
                          handshake=self._handshake(iface, st), rx=Bytes(st.rx), tx=Bytes(st.tx), keepalive=None),)

    def link_handshake(self, iface: str) -> Handshake:
        st = self.slots.get(iface)
        return Handshake(present=st is not None and st.up, at=None if st is None else self._handshake(iface, st))

    def link_addrs(self, iface: str) -> tuple[IfAddr4, ...]:
        st = self.slots.get(iface)
        if st is None or not st.up:
            return ()
        return (IfAddr4(f"{_hosts(st.link.net)[0]}/30"),)

    def host_put(self, spec: HostSpec) -> HostPut:
        changed, self.fw = spec != self.fw, spec
        return HostPut(changed=changed)

    def host_state(self) -> HostState:
        return HostState(table=self.fw is not None, accepted=self.fw is not None, in_file=True, nat=True)

    def host_set(self, name: str) -> SetLive:
        """`fw.host_set`: набор принятой таблицы как поставлен."""
        elems = () if self.fw is None else tuple(getattr(self.fw, name, ()) or ())
        return SetLive(present=self.fw is not None, elems=elems)

    def default_devs(self) -> tuple[IfName, ...]:
        """`route.default_devs`: внешний интерфейс сервера один."""
        return (IfName(WAN),)

    def fw_rivals(self) -> Rivals:
        """`host.fw_rivals`: ни ufw, ни firewalld на сервере нет."""
        return Rivals(ufw=False, firewalld=False)

    def admin_dns(self) -> AdminDns:
        """`dns.admin_state`: резолвера администратора на сервере нет (эталонам он не нужен)."""
        return AdminDns(installed=False, upstream=None, active=None)

    def sshd_ports(self) -> tuple[Port, ...]:
        """`host.sshd_listening` / `host.sshd_effective`: sshd сервера слушает свой порт."""
        return (Port(SSH_PORT),)

    def sshd_owner(self) -> SshdOwner:
        return SshdOwner(kind="", port=Port(SSH_PORT), detail="", files=())

    def host_render(self, spec: HostSpec) -> str:
        return "table inet awg_bot_guard {}"

    def unit_state(self, name: str) -> UnitState:
        """`unit.state`: юниты сервера запущены с автозапуском; юнит снятого линка — не найден."""
        return UnitState(active="active", file_state="enabled", result="success")


LINK_ANSWERS: dict[str, str] = {
    "update.state": "update_state", "link.slot_join": "slot_join", "link.slot_rekey": "slot_rekey",
    "link.slot_put": "slot_put", "link.slot_reset": "slot_reset", "link.slot_rollback": "slot_rollback",
    "link.slot_side": "slot_side", "link.slot_ping": "slot_ping", "unit.state": "unit_state",
    "iface.heads": "heads", "fw.host_put": "host_put", "fw.host_state": "host_state", "fw.host_set": "host_set",
    "route.default_devs": "default_devs", "host.fw_rivals": "fw_rivals", "dns.admin_state": "admin_dns",
    "host.sshd_listening": "sshd_ports", "host.sshd_effective": "sshd_ports", "host.sshd_owner": "sshd_owner",
    "fw.host_render": "host_render",
}

__all__ = ["ENDPOINT", "Keys", "LINK_ANSWERS", "LinkHost", "SlotState", "wg_key"]
