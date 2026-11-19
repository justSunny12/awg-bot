"""_numbers.py — номер, линк, порт и /30 следующего слота; можно ли завести ещё один слот.

Правило — как в 4.2.0: слоты не развёрнуты (нет линка обвязки) — `not_setup`; строк слотов уже столько, сколько
позволяет `app.routing.gateways_max`, — `max`; дальше первый свободный номер по порядку: занятый строкой, заявкой
(номера, которые назвал вызывающий) или хвостом (`_tails`) — пропускается; номер выше потолка адресов в туннеле
(`SLOTS_MAX`) — `max`; для номера нет порта или /30 в `app.routing.link_ports` / `link_cidrs` — `no_port` /
`no_cidr`; имя линка, порт или /30 уже у другой строки или заявки — номер пропускается. Линк номера 1 — линк
обвязки, прочих — `awglink<N>`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Literal

from awgbot.agent.slots import _tails
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._slot import base_link, link_name
from awgbot.agent.slots.model import GATEWAYS_MAX, LINK_CIDRS, LINK_PORTS, SLOTS_MAX, CanAdd

Why = Literal["not_setup", "max", "no_port", "no_cidr"]


@dataclass(frozen=True)
class Spot:
    """Место нового слота: номер, имя линка, порт, /30."""
    slot: int
    link_if: str
    port: int
    cidr: str


def gateways_max(ctx: Ctx) -> int:
    return max(0, min(SLOTS_MAX, int(ctx.conf.get(GATEWAYS_MAX))))


def free(ctx: Ctx, taken: Iterable[tuple[int, str, int, str]] = ()) -> Spot | Why:
    """Место следующего слота. `taken` — места, уже занятые заявками без строки (номер, линк, порт, /30)."""
    base = base_link(ctx)
    if base is None:
        return "not_setup"
    rows = ctx.store.rows.all()
    ceiling = gateways_max(ctx)
    if len(rows) >= ceiling:
        return "max"
    busy: list[tuple[int, str, int, str]] = [(r.id, r.link_if, r.link_port, r.link_cidr) for r in rows]
    busy += list(taken)
    used_ids = {b[0] for b in busy} | _tails.numbers(ctx)
    used_if = {b[1] for b in busy}
    used_port = {b[2] for b in busy}
    used_cidr = {b[3] for b in busy}
    ports = [int(p) for p in ctx.conf.get(LINK_PORTS)]
    cidrs = [str(c) for c in ctx.conf.get(LINK_CIDRS)]
    for n in range(1, ceiling + 1):
        if n in used_ids:
            continue
        if n > SLOTS_MAX:
            return "max"
        if n > len(ports):
            return "no_port"
        if n > len(cidrs):
            return "no_cidr"
        iface, port, cidr = link_name(base, n), ports[n - 1], cidrs[n - 1]
        if iface in used_if or port in used_port or cidr in used_cidr:
            continue
        return Spot(slot=n, link_if=iface, port=port, cidr=cidr)
    return "max"


def can_add(ctx: Ctx) -> CanAdd:
    got = free(ctx)
    ceiling = gateways_max(ctx)
    if isinstance(got, Spot):
        return CanAdd(ok=True, why="", max=ceiling)
    return CanAdd(ok=False, why=got, max=ceiling)


__all__ = ["Spot", "Why", "can_add", "free", "gateways_max"]
