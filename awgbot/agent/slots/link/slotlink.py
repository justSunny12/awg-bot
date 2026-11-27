"""slotlink.py — линк слота, каким его называют службе хоста (`core.link.model.SlotLink`), и адреса сторон.

Значения слота — из базы, а служба хоста пишет их в конфиги AWG обеих сторон: строка не по форме (перевод строки в
подсети дал бы конфигу лишнюю строку) до службы хоста не доходит — `invalid{why: slot_row}`. База — не только
свои записи: её приносит и восстановление копии.

`endpoint_host` — собственный адрес сервера (`configs.own_host`: `network.self_host`, иначе адрес для
пользователей) живым значением на момент вызова: после правки адреса конфиг шлюзовой стороны не несёт прежний до
перезапуска агента; не задан — служба хоста возьмёт первый глобальный адрес интерфейса. `keepalive` — тем же
значением, что у пиров устройств (`configs.keepalive`).
"""
from __future__ import annotations

import ipaddress
import re
from typing import Final, Sequence

from awgbot.agent.slots._ctx import Ctx, main_subnet
from awgbot.core.link.model import SlotLink
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, IfName, Net4, Port

_LINK_IF: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,14}")     # имя интерфейса линка — как его принимает скрипт
_HOST_MAX: Final = 253
_KEEPALIVE: Final = re.compile(r"\d{1,5}(-\d{1,5})?")


def sides(cidr: str) -> tuple[Addr4, Addr4]:
    """Адреса сторон линка: сервер — первый адрес хоста подсети, шлюз — второй. Не подсеть — `ValueError`."""
    hosts = list(ipaddress.IPv4Network(str(cidr), strict=False).hosts())
    if len(hosts) < 2:
        raise ValueError(f"{cidr}: в подсети линка нет двух адресов")
    return Addr4(str(hosts[0])), Addr4(str(hosts[1]))


def _bad(slot: int) -> ApiError:
    return ApiError("invalid", {"why": "slot_row", "slot": int(slot)})


def slot_link(ctx: Ctx, slot: int, link_if: str, port: int, cidr: str, peer_nets: Sequence[str] = ()) -> SlotLink:
    """Линк слота для шага службы хоста; строка не по форме (имя, подсеть, порт) — `invalid{why: slot_row}`."""
    try:
        net = ipaddress.IPv4Network(str(cidr))
    except ValueError:
        raise _bad(slot) from None
    if str(net) != str(cidr) or net.prefixlen > 30 or not 1 <= int(port) <= 65535 \
            or not _LINK_IF.fullmatch(str(link_if)):
        raise _bad(slot)
    host = str(ctx.configs.own_host() or "").strip()
    keepalive = str(ctx.configs.keepalive() or "").strip()
    subnet = main_subnet(ctx)
    return SlotLink(iface=IfName(link_if), port=Port(int(port)), net=Net4(str(net)),
                    endpoint_host=host if host and len(host) <= _HOST_MAX else None,
                    keepalive=keepalive if _KEEPALIVE.fullmatch(keepalive) else None,
                    peer_lan_nets=tuple(Net4(str(n)) for n in peer_nets),
                    client_subnet=None if subnet is None else Net4(subnet))


__all__ = ["sides", "slot_link"]
