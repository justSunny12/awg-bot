"""pkg.py — форма пакета переезда: заголовок записи, части под ключом пакета, часть `vpn` параметрами.

Пакет — шифротекст частей (`PARTS`) под ключом пакета; часть `ui` (живое меню и служебные сообщения чатов бота
основы) и часть `jrn` (журнал) — необязательны. Часть `vpn` — интерфейсы основы параметрами (образ интерфейса
`peers.package_image`), из них второй сервер поднимает клоны; текста конфига, хуков, `Table`, `DNS`, путей в пакете нет.
Адреса зоны — только IPv4.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.wire.pair.words import AwgParam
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


VpnFault = Literal["no_ifaces", "shape", "key", "addr", "port", "obf", "ipv6", "peers"]


class VpnPartError(ValueError):
    def __init__(self, code: VpnFault) -> None: ...


def vpn_encode(part: VpnPart) -> dict[str, object]: ...


def vpn_decode(raw: object) -> VpnPart:
    """Не по форме — `VpnPartError`."""


__all__ = ["MAX_PEERS", "MAX_PROBES", "PARTS", "PARTS_OPTIONAL", "PKG_FORMAT", "VpnFault", "VpnIface", "VpnPart",
           "VpnPartError", "VpnPeer", "vpn_decode", "vpn_encode"]
