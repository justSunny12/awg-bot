"""nets.py — локальные подсети слота (разбор пачки и запись) и VPN-транзит слота.

Разбор пачки (`sort_out`) — по порядку присланного, причина у каждой отвергнутой одна, первая по порядку проверок:
больше `LAN_SUBNETS_MAX` взятых (`many`) — тот же предел, что проверка документа на шлюзе; не подсеть (`format`);
не IPv4 (`ipv6`); не в частном диапазоне (`public`); шире /16 (`wide`); один адрес (`host`); внутри пространства
адресов в туннеле (`reserved`, `other` — пространство); пересекается с уже взятой подсетью списка (`overlap`);
адрес в туннеле пересекается с адресом уже взятой (`twin`); подсеть пользователей (`users`); подсеть линка
какого-либо слота (`link`). Подсети других шлюзов не задевают: снаружи шлюза сеть видна по адресам в туннеле, и
одинаковые подсети за разными шлюзами не спорят.

Слот чужой линии подсети и транзит записывает так же: решение уходит шлюзу, когда он придёт с линией сервера.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Final, Literal

from awgbot.agent.access.model import DeviceId
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.lanmap import space as sp
from awgbot.agent.slots.model import LAN_NEEDED, LAN_SUBNETS_MAX, NO_DEVICE, LanRefused
from awgbot.agent.slots.store import SlotRow
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Net4

Why = Literal["many", "format", "ipv6", "public", "wide", "host", "reserved", "overlap", "twin", "users", "link"]

REFUSED_SHOWN: Final = 3                # отказ «ни одной годной» несёт первые отказы — их и показывает экран
ENTRY_MAX: Final = 64                   # знаков присланной записи в отказе
_SPLIT: Final = re.compile(r"[\s,;]+")


def blank(text: str) -> bool:
    """Пусто или «—» — убрать все подсети."""
    return not text or text in ("-", "—")


def _refused(tok: str, why: Why, other: object = None, twin: object = None, other_twin: object = None
             ) -> LanRefused:
    def net(v: object) -> Net4 | None:
        return None if v is None else Net4(str(v))
    return LanRefused(entry=tok[:ENTRY_MAX], why=why, other=net(other), twin=net(twin), other_twin=net(other_twin))


def sort_out(slot: int, text: str, space: sp.Net, users: list[str], links: list[str]
             ) -> tuple[list[sp.Net], list[LanRefused]]:
    """(взятые, отвергнутые) по порядку присланного."""
    kept: list[sp.Net] = []
    refused: list[LanRefused] = []
    user_nets = [_net(u) for u in users]
    link_nets = [_net(c) for c in links]
    for tok in _SPLIT.split(text):
        if not tok:
            continue
        if len(kept) >= LAN_SUBNETS_MAX:
            refused.append(_refused(tok, "many"))
            continue
        try:
            got = ipaddress.ip_network(tok, strict=False)
        except ValueError:
            refused.append(_refused(tok, "format"))
            continue
        if not isinstance(got, ipaddress.IPv4Network):
            refused.append(_refused(tok, "ipv6"))
            continue
        net = got
        if not sp.private(net):
            refused.append(_refused(tok, "public"))
            continue
        if sp.too_wide(net):
            refused.append(_refused(tok, "wide"))
            continue
        if net.prefixlen > 30:
            refused.append(_refused(tok, "host"))
            continue
        if sp.in_space(net, space):
            refused.append(_refused(tok, "reserved", other=space))
            continue
        if any(net.overlaps(k) for k in kept):
            # на шлюзе своя сеть одна: пересечения внутри набора подсетей обвязка шлюза не принимает
            refused.append(_refused(tok, "overlap"))
            continue
        other = sp.twin_clash(slot, net, kept, space)
        if other is not None:
            refused.append(_refused(tok, "twin", other=other, twin=sp.twin_net(slot, net, space),
                                    other_twin=sp.twin_net(slot, other, space)))
            continue
        if any(u is not None and net.overlaps(u) for u in user_nets):
            # подсеть пользователей — в AllowedIPs линка каждого шлюза, аплинк шлюза — адрес из неё
            refused.append(_refused(tok, "users"))
            continue
        if any(c is not None and net.overlaps(c) for c in link_nets):
            refused.append(_refused(tok, "link"))
            continue
        kept.append(net)
    return kept, refused


def _net(raw: str) -> sp.Net | None:
    try:
        return sp.net_of(raw)
    except ValueError:
        return None


def refused_data(refused: list[LanRefused]) -> list[dict[str, object]]:
    """Первые отказы данными отказа `lan_refused`."""
    return [{"entry": r.entry, "why": r.why, "other": r.other, "twin": r.twin, "other_twin": r.other_twin}
            for r in refused[:REFUSED_SHOWN]]


ModeRefused = Literal["", "lan_needed", "no_device"]       # код отказа VPN-транзиту; пусто — можно


def mode_refused(ctx: Ctx, row: SlotRow, on: bool) -> ModeRefused:
    """Почему VPN-транзит слоту не включить (код договора; пусто — можно). Включение требует локальной подсети — по
    ней шлюз находит свой адрес — и устройства слота: без аплинка транзиту не работать. Выключение возможно
    всегда."""
    if not on:
        return ""
    if not row.lan_subnets:
        return LAN_NEEDED
    try:
        ctx.devices.get(DeviceId(row.device))
    except ApiError:
        return NO_DEVICE
    return ""


__all__ = ["REFUSED_SHOWN", "blank", "mode_refused", "refused_data", "sort_out"]
