"""pkg.py — форма пакета переезда: заголовок записи, части под ключом пакета, часть `vpn` параметрами.

Пакет — шифротекст частей (`PARTS`) под ключом пакета; часть `ui` (живое меню и служебные сообщения чатов бота
основы) и часть `jrn` (журнал) — необязательны. Часть `vpn` — интерфейсы основы параметрами (образ интерфейса
`peers.package_image`), из них второй сервер поднимает клоны; текста конфига, хуков, `Table`, `DNS`, путей в пакете нет.
Адреса зоны — только IPv4.
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Annotated, Final, Literal, cast

from awgbot.agent.wire import _shape
from awgbot.agent.wire.pair.words import AwgParam
from awgbot.agent.wire.quorum.addrs import is_probe
from awgbot.proto.types import Addr4, IfAddr4, IfName, Max, Port, WgKey, WgPriv

PKG_FORMAT: Final = 1                    # метка формы записи пакета (одна)
PARTS: Final = ("vpn", "conf.agent", "conf.bot", "app_guest", "lists", "ui", "db", "jrn")
PARTS_OPTIONAL: Final = frozenset({"jrn", "ui"})
MAX_PEERS: Final = 4096
MAX_PROBES: Final = 64


@dataclass(frozen=True)
class VpnPeer:
    pub: WgKey
    psk: WgPriv | None
    ip: Addr4                             # ровно один адрес /32


@dataclass(frozen=True)
class VpnIface:
    """Интерфейс основы параметрами; `probes` и `probe_resp` — пиры-зонды кворума и адрес ответчика клона."""
    name: IfName
    addr: IfAddr4
    port: Port
    priv: WgPriv
    obf: Annotated[tuple[AwgParam, ...], Max(32)]   # параметры протокола, кроме I1–I5
    peers: Annotated[tuple[VpnPeer, ...], Max(MAX_PEERS)]
    mtu: int | None = None
    probe_resp: IfAddr4 | None = None
    probes: Annotated[tuple[VpnPeer, ...], Max(MAX_PROBES)] = ()


@dataclass(frozen=True)
class VpnPart:
    ifaces: tuple[VpnIface, ...]          # основной — первым
    admin: Annotated[tuple[Addr4, ...], Max(64)]      # адреса устройств администратора (для резолвера зоны)
    dns: Annotated[tuple[Addr4, ...], Max(8)]
    upstreams: Annotated[tuple[Addr4, ...], Max(8)]
    tz: Annotated[str, Max(64)]


# ipv6 — адрес зоны (`admin`, `dns`, `upstreams`) не IPv4: зона резерва IPv4-only; адрес интерфейса, пира или зонда
# не по форме (в том числе IPv6) либо пир вне подсети интерфейса — addr; ключ — key; порт — port; обфускация — obf;
# пиров или зондов больше предела — peers; прочая форма — shape
VpnFault = Literal["no_ifaces", "shape", "key", "addr", "port", "obf", "ipv6", "peers"]


class VpnPartError(ValueError):
    def __init__(self, code: VpnFault) -> None:
        super().__init__(code)
        self.code: VpnFault = code


def vpn_encode(part: VpnPart) -> dict[str, object]:
    return cast("dict[str, object]", _shape.dump(part))


def vpn_decode(raw: object) -> VpnPart:
    """Не по форме — `VpnPartError`."""
    if not isinstance(raw, dict) or not isinstance(raw.get("ifaces"), list) or not raw["ifaces"]:
        raise VpnPartError("no_ifaces")
    try:
        part = _shape.build(VpnPart, raw)
    except _shape.Bad as e:
        raise VpnPartError(_fault(e)) from None
    for i in part.ifaces:
        if _IFNAME.fullmatch(i.name) is None or (i.mtu is not None and not 576 <= i.mtu <= 9000):
            raise VpnPartError("shape")
        net = ipaddress.IPv4Interface(i.addr).network
        for o in i.obf:
            if o.key not in _OBF_KEYS or _OBF_VALUE.fullmatch(o.value) is None:
                raise VpnPartError("obf")
        if any(ipaddress.IPv4Address(p.ip) not in net for p in i.peers):
            raise VpnPartError("addr")
        if i.probes or i.probe_resp is not None:
            # пиры-зонды кворума — только адреса блока зондов; ответчик клона — из блока, /26 половины линии
            if i.probe_resp is None or not is_probe(i.probe_resp) or not i.probe_resp.endswith("/26"):
                raise VpnPartError("addr")
            if any(not is_probe(p.ip) for p in i.probes):
                raise VpnPartError("addr")
    if any(ord(ch) < 33 or ord(ch) == 127 for ch in part.tz):
        raise VpnPartError("shape")                       # имя зоны времени ляжет строкой настроек: без пробелов и управляющих
    return part


# ключи протокола AmneziaWG, которые едут в пакете (I1–I5 — нет: их ставит зона клона)
_OBF_KEYS: Final = frozenset({"Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4", "H1", "H2", "H3", "H4",
                              "HeaderProtectionKey", "ContentPaddingAddition", "RekeyAfterTime", "RekeyTimeout",
                              "RejectAfterTime", "KeepaliveTimeout", "MaxHandshakeAttempts", "RandomTrailers",
                              "DisableCookies"})
_OBF_VALUE: Final = re.compile(r"[0-9]{1,10}(-[0-9]{1,10})?")       # число или диапазон, ничего больше
_IFNAME: Final = re.compile(r"[a-z][a-z0-9]{1,14}")


def _fault(e: _shape.Bad) -> VpnFault:
    """Код отказа по месту: адреса зоны не IPv4 — `ipv6`; ключ, адрес, порт, обфускация, пиры — своим кодом."""
    leaf = e.field.rsplit(".", 1)[-1].split("[", 1)[0]
    if leaf in ("admin", "dns", "upstreams") and e.code == "value":
        return "ipv6"
    if leaf in ("priv", "pub", "psk"):
        return "key"
    if leaf in ("addr", "ip", "probe_resp"):
        return "addr"
    if leaf == "port":
        return "port"
    if leaf == "obf" or ".obf[" in e.field:
        return "obf"
    if leaf in ("peers", "probes") and e.code == "long":
        return "peers"
    return "shape"


__all__ = ["MAX_PEERS", "MAX_PROBES", "PARTS", "PARTS_OPTIONAL", "PKG_FORMAT", "VpnFault", "VpnIface", "VpnPart",
           "VpnPartError", "VpnPeer", "vpn_decode", "vpn_encode"]
