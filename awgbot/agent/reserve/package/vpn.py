"""vpn.py — часть `vpn` пакета: интерфейсы основы параметрами (образ интерфейса `peers.package_image`) и поля зоны.

Из образа берутся только поля, без которых клон не поднять: адрес, порт, закрытый ключ, MTU, параметры протокола
(кроме I1–I5, значения — только число или диапазон), пиры — открытый ключ, общий ключ, адрес в туннеле. Хуков,
`Table`, `DNS`, путей в образе нет и в пакет они не идут: конфиг клона второй сервер собирает сам из проверенных
полей. Пир с адресом вне подсети интерфейса отбрасывается; пиры-зонды кворума (адрес из блока зондов, правило зондов
на интерфейсе действует) едут отдельным полем `probes` и ставятся на клон, его ответчик — следующий адрес за вторым
адресом интерфейса основы из блока (`probe_resp`). Второго адреса в образе нет — он из адресов интерфейса
(`peers.addrs`); нет второго адреса — зондов в пакете нет.

Адреса зоны (`admin`, `dns`, `upstreams`) — только IPv4: гостевая зона IPv4-only; адрес IPv6 сборка не кладёт
(строка журнала), проверка второго сервера часть с ним отвергает.
"""
from __future__ import annotations

import ipaddress
import logging
import re
from typing import Final, Protocol, Sequence

from awgbot.agent.peers.model import IfaceImage
from awgbot.agent.quorum.model import probe_rule_on
from awgbot.agent.reserve.package.model import PkgFailed
from awgbot.agent.wire.pair.pkg import MAX_PEERS, MAX_PROBES, VpnIface, VpnPart, VpnPeer, vpn_encode
from awgbot.agent.wire.pair.words import AwgParam
from awgbot.agent.wire.quorum.addrs import is_probe
from awgbot.proto.types import Addr4, IfAddr4, IfName, WgKey, WgPriv

log = logging.getLogger("awgbot.agent.reserve.package")

_B64: Final = re.compile(r"[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=\Z")
_OBF_VALUE: Final = re.compile(r"[0-9]{1,10}(-[0-9]{1,10})?\Z")         # число или диапазон, ничего больше
# параметры протокола, которые едут, — в порядке конфига (I1–I5 ставит зона клона)
OBF_KEYS: Final = ("Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4", "H1", "H2", "H3", "H4", "HeaderProtectionKey",
                   "ContentPaddingAddition", "RekeyAfterTime", "RekeyTimeout", "RejectAfterTime", "KeepaliveTimeout",
                   "MaxHandshakeAttempts", "RandomTrailers", "DisableCookies")


class Addrs(Protocol):
    def __call__(self, iface: IfName) -> Sequence[IfAddr4]: ...


def _ok_key(v: str | None) -> bool:
    return bool(v) and _B64.match(str(v)) is not None


def iface_part(img: IfaceImage, addrs: Sequence[str]) -> VpnIface:
    """Один интерфейс образа → поле `ifaces[]` пакета. Закрытый ключ не по форме, адрес не разобрался —
    `PkgFailed("parts", "vpn")`."""
    primary = next((a for a in addrs if not is_probe(a)), str(img.addr))
    try:
        net = ipaddress.IPv4Interface(primary).network
    except ValueError:
        raise PkgFailed("parts", "vpn") from None
    if not _ok_key(img.priv):
        raise PkgFailed("parts", "vpn")
    opts = {o.key: str(o.value).strip() for o in img.opts}
    obf = tuple(AwgParam(key=k, value=opts[k]) for k in OBF_KEYS if k in opts and _OBF_VALUE.match(opts[k]))
    rule = probe_rule_on([IfAddr4(a) for a in addrs] or [img.addr])
    peers: list[VpnPeer] = []
    probes: list[VpnPeer] = []
    for p in img.peers[:MAX_PEERS]:
        if not (_ok_key(p.pub) and (not p.psk or _ok_key(p.psk))):
            continue
        peer = VpnPeer(pub=WgKey(p.pub), psk=WgPriv(p.psk) if p.psk else None, ip=Addr4(str(p.ip)))
        if rule and is_probe(str(p.ip)):
            probes.append(peer)                           # пир-зонд кворума — на клон отдельным полем
            continue
        try:
            if ipaddress.ip_address(str(p.ip)) not in net:
                continue                                  # адрес вне подсети интерфейса — не в клон
        except ValueError:
            continue
        peers.append(peer)
    resp: IfAddr4 | None = None
    second = next((a for a in addrs if is_probe(a)), "") if rule else ""
    if second and probes:
        try:
            si = ipaddress.ip_interface(second.split("#", 1)[0].strip())
            resp = IfAddr4(f"{si.ip + 1}/{si.network.prefixlen}")   # ответчик клона — следующий адрес
        except ValueError:
            resp = None
    return VpnIface(name=img.name, addr=IfAddr4(primary), port=img.port, priv=img.priv, obf=obf,
                    peers=tuple(peers), mtu=int(img.mtu) if img.mtu else None, probe_resp=resp,
                    probes=tuple(probes[:MAX_PROBES]) if resp is not None else ())


def _ipv4_only(what: str, addrs: Sequence[str]) -> list[Addr4]:
    out: list[Addr4] = []
    for a in addrs:
        try:
            ok = ipaddress.ip_address(str(a).strip()).version == 4
        except ValueError:
            ok = True                                     # не адрес — пусть скажет проверка второго сервера
        if ok:
            out.append(Addr4(str(a)))
        else:
            log.warning("пакет переезда: %s %s — не IPv4, зона второго сервера его не примет — не кладу", what, a)
    return out


def part(images: Sequence[IfaceImage], addrs: Addrs, *, admin: Sequence[str], dns: Sequence[str],
         upstreams: Sequence[str], tz: str) -> dict[str, object]:
    """Часть VPN целиком: интерфейсы (основной первым) и поля зоны. Интерфейсов нет — `PkgFailed("parts", "vpn")`."""
    if not images:
        raise PkgFailed("parts", "vpn")
    ifaces = tuple(iface_part(img, [str(a) for a in addrs(img.name)]) for img in images)
    return vpn_encode(VpnPart(ifaces=ifaces, admin=tuple(_ipv4_only("адрес администратора", admin)[:64]),
                              dns=tuple(_ipv4_only("DNS", dns)[:8]),
                              upstreams=tuple(_ipv4_only("вышестоящий DNS", upstreams)[:8]), tz=str(tz or "")))


__all__ = ["OBF_KEYS", "iface_part", "part"]
