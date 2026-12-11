"""_common.py — общее резолверам модуля: частный ли адрес, адрес резолвера в подсети, исход исполнителя."""
from __future__ import annotations

import ipaddress
from typing import Final, Sequence, TypeVar

from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Iface
from awgbot.agent.resolver.model import SCRIPT
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, IfName

H = TypeVar("H")

# частные диапазоны — те же, что проверяет установщик: `is_private` у ipaddress шире (документационные и
# служебные сети он тоже считает частными)
RFC1918: Final = tuple(ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def private(addr: str) -> bool:
    """Адрес из частного диапазона — отвечать на нём должен этот хост."""
    try:
        ip = ipaddress.IPv4Address(str(addr or "").strip())
    except ValueError:
        return False
    return any(ip in n for n in RFC1918)


def first_addr(iface: Iface) -> Addr4:
    """Адрес резолвера в подсети интерфейса — первый адрес подсети («10.8.1.0/24» → «10.8.1.1»)."""
    net = ipaddress.IPv4Network(str(iface.subnet), strict=False)
    return Addr4(str(net.network_address + 1))


def iface_of(peers: peers_api.Ifaces, name: IfName) -> Iface | None:
    """Интерфейс сервера по имени среди `peers.ifaces()`, затем среди `peers.former()`: прежний основной находится,
    пока его строка стоит, и до гашения, и после (подсеть — по префиксу строки, служба хоста о нём не
    спрашивается) — иначе повтор снятия адреса резолвера его подсети не нашёл бы его."""
    found = next((i for i in peers.ifaces() if i.name == name), None)
    return found if found is not None else next((i for i in peers.former() if i.name == name), None)


def main_of(peers: peers_api.Ifaces) -> Iface | None:
    return next((i for i in peers.ifaces() if i.role == "main"), None)


def nets_of(ifaces: Sequence[Iface]) -> list[ipaddress.IPv4Network]:
    out: list[ipaddress.IPv4Network] = []
    for i in ifaces:
        try:
            out.append(ipaddress.IPv4Network(str(i.subnet), strict=False))
        except ValueError:
            continue
    return out


def ran_ok(ran: Ran[H]) -> None:
    """Исполнитель отказал или снят по сроку — `failed{why: script, end, ran_why, detail}`."""
    if ran.end != "ok":
        raise ApiError("failed", {"why": SCRIPT, "end": ran.end, "ran_why": ran.why or "", "detail": ran.text})


__all__ = ["RFC1918", "first_addr", "iface_of", "main_of", "nets_of", "private", "ran_ok"]
