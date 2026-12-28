"""vpn.py — «🔀 VPN за шлюзом»: режим, состояние, рецепт роутера, общие и свои списки, подробности.

Режим, подсети и службы знает сервер — они на экране всегда. Остальное говорит сам шлюз одной пачкой; не ответил —
экран открывается и говорит, что связи нет: «не узнать» не выглядит ни «работает», ни нулём. Свои домены и проверки
шлюз читает у своей службы хоста — рядом с пачкой и с пределом: зависший шлюз не держит экран. У выключенного своих
доменов не спрашивают: их скрипта на шлюзе нет, и ни «не прочитан», ни «нет» о них не правда. Не спрашивают и того, чего
экран не покажет: проверок у выключенного, помех SMB — когда служб за шлюзами нет. Шлюз на другой версии
команд сервера не принимает: действий ему экран не предлагает и говорит, что его сначала обновить.

«включить» без подсетей — окно, а не вопрос: без них VPN за шлюзом некуда пускать. Свои домены правят ввод и
«убрать» (`own.py`).
"""
from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.lan import api as lan_api
from awgbot.agent.gw.lan.model import Transit
from awgbot.agent.gw.mon import api as mon_api
from awgbot.agent.gw.mon.model import Health
from awgbot.agent.gw.own import api as own_api
from awgbot.agent.gw.own.model import Item, Own
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import NO_SLOT, Lan, Slot, Smb
from awgbot.bot import errors, paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import domains as owned
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.keyboards.gateways import vpn as vkb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.render.clock import Clock
from awgbot.render.gateways import domains as dw
from awgbot.render.gateways import terms as words
from awgbot.render.gateways import vpn as vw
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step

TUNNEL_SHOWN: Final = 2                  # адресов в туннеле поимённо; больше — первый и дверь к остальным


@dataclass(frozen=True)
class Far:
    """Ответ шлюза; `items`, `health` — со слов его службы хоста: `None` — не прочитаны (у выключенного их не
    спрашивали)."""
    transit: Transit | None
    own: Own
    server: Server
    items: Sequence[Item] | None
    health: Health | None


@dataclass(frozen=True)
class Seen:
    """`far` — `None`: шлюз не ответил; `blocked` — что мешает SMB в туннеле (код), пусто — ничего, не узнать или
    служб за шлюзами нет."""
    slot: Slot
    lan: Lan
    smb: Smb
    far: Far | None
    blocked: str = ""


async def _nothing() -> None:
    return None


async def _seen(link: Link, slot: int) -> Seen:
    slots = link.of(slots_api.Api, "slots")
    own = link.of(own_api.Api, "gw.own", to=slot)
    here = await link.batch(slots.get.call(slot), slots.lan.call(slot), slots.smb.call(slot))
    row, lan, smb = reads.batch_ok(here, NO_SLOT)
    there, items, health, tunnel = await asyncio.gather(
        link.batch(link.of(lan_api.Api, "gw.lan", to=slot).state.call(), own.state.call(),
                   link.of(channel_api.Api, "gw.channel", to=slot).server.call(), to=slot),
        reads.tried(own.items(), limit=common.SLOW_READ) if row.lan_mode else _nothing(),
        reads.tried(link.of(mon_api.Api, "gw.mon", to=slot).state(), limit=common.SLOW_READ) if row.lan_mode else _nothing(),
        reads.tried(slots.smb_tunnel(), limit=common.SLOW_READ) if smb.own or smb.peer else _nothing())
    got = [common.far(one) for one in there]
    far = None if any(one is None for one in got[1:]) else Far(got[0], got[1], got[2], common.far(items), common.far(health))
    block = common.far(tunnel)
    return Seen(row, lan, smb, far, "" if block is None else str(block.blocked))


def _state(f: Far | None) -> str:
    """По проверкам VPN за шлюзом: 🟢 — только при ответе, когда ни одна не провалилась и все проверены."""
    if f is None:
        return words.NO_LINK
    if f.health is None:
        return vw.UNKNOWN
    lan = [c for c in f.health.checks if c.group == "lan" and not c.off]
    bad = [str(c.code) for c in lan if c.ok is False and not c.heal]
    if bad:
        return vw.broken(bad)
    return vw.UNCHECKED if not lan or any(c.ok is None for c in lan) else vw.WORKS


def _mode(s: Seen) -> str:
    on = s.slot.lan_mode
    shown = vw.ON if on else vw.OFF
    return f"{shown} · {vkb.mode(int(s.slot.id), on, bool(s.lan.nets))}" if s.slot.usable else shown


def _shared(t: Transit, clock: Clock) -> str:
    when = clock.tg_r(t.updated_at) if t.updated_at else ""
    return vw.shared(None if t.domains is None else int(t.domains), None if t.nets is None else int(t.nets), when)


def _rows(s: Seen, clock: Clock) -> list[tuple[str, str]]:
    slot, f = int(s.slot.id), s.far
    rows = [(vw.MODE, _mode(s))]
    if s.slot.lan_mode:
        rows += [(vw.STATE, _state(f)), (vw.ROUTER, f"{vw.COMMANDS} · {vkb.router(slot)}")]
    off = "" if s.slot.lan_mode else dw.WHEN_OFF
    if f is None:
        return [*rows, (vw.SHARED, words.NO_LINK), (dw.OWN, off or words.NO_LINK)]
    if f.transit is not None:
        rows.append((vw.SHARED, _shared(f.transit, clock)))
    return [*rows, (dw.OWN, off or dw.counts(f.own.vpn, f.own.ru))]


def _listing(slot: int, f: Far, page: int) -> str:
    """Свои домены одной таблицей страницами и «➕» под ней; не прочитаны — так и сказано."""
    if f.items is None:
        return rich.para(dw.ITEMS_UNREAD) + owned.under(slot, 0, 1)
    chunk, cur, total = paging.cut(list(enumerate(owned.ordered(f.items))), page, paging.ROWS, paging.ROWS)
    rows = [(dw.row(i.kind, i.domain), f"{dw.where(i.kind)} · {owned.remove(slot, n, i)}") for n, i in chunk]
    return rich.facts(rows) + owned.under(slot, cur, total)


def _virtual(slot: int, f: Far | None) -> str:
    if f is None:
        return words.NO_LINK
    nets = [str(n) for n in f.server.lan_virtual]
    more = vkb.tunnel(slot, vw.rest(len(nets) - 1)) if len(nets) > TUNNEL_SHOWN else ""
    return vw.virtual(nets, more)


def _details(s: Seen) -> str:
    f = s.far
    t = f.transit if f is not None else None
    rows = [] if t is None else [(vw.IFACE, vw.iface(t.iface, t.addr)),
                                 (vw.FROM_ROUTER, vw.packets(None if t.lan_pkts is None else int(t.lan_pkts)))]
    rows.append((vw.IN_TUNNEL, _virtual(int(s.slot.id), f)))
    if t is not None:
        rows.append((vw.DNS, vw.dns(t.resolver, t.uplink)))
    rows.append((vw.SMB, vw.smb(int(s.smb.own), int(s.smb.peer), s.smb.delivery.state == "none")))
    why = vw.smb_blocked(s.blocked)
    if why:
        rows.append((vw.SMB_TUNNEL, why))
    return rich.fold(vw.DETAILS, rich.facts(rows))


def _parts(s: Seen, page: int, clock: Clock) -> screens.Parts:
    slot, f = int(s.slot.id), s.far
    name = words.name(slot, s.slot.name)
    blocks = [rich.path(*kb.path_of(slot, name), Step(words.step(words.VPN), kb.at(kb.VPN, slot).pack())),
              rich.facts(_rows(s, clock))]
    if not s.slot.usable:
        blocks.append(rich.para(words.OTHER_LINE))
    elif f is not None:
        o = f.own
        if o.active:
            blocks.append(dw.sync(o.sync, int(o.pending), o.broken, o.detail,
                                  [(str(r.domain), str(r.why)) for r in o.rejected]))
        if s.slot.lan_mode:
            blocks.append(_listing(slot, f, page))
    shared_on = f is not None and f.own.active
    blocks += [_details(s), rich.quote(*vw.note(shared_on), more=True)]
    return "".join(blocks), common.under()


async def _screen(slot: int, *, link: Link, clock: Clock, place: Place | None = None, **_: Any) -> screens.Parts:
    return _parts(await _seen(link, slot), paging.page_of(place, owned.LIST, slot), clock)


screens.register(kb.VPN_KIND, _screen, role=ADMIN)


async def on_open(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  **data: Any) -> None:
    slot = callback_data.slot
    if callback_data.val == vkb.NO_NETS:
        await errors.tell(cb, vw.NETS_FIRST)
        return
    place = show.origin(cb)[1]
    await common.opened(cb, db, state, dict(data, link=link, clock=clock),
                        lambda: _screen(slot, link=link, clock=clock, place=place))


def make_router() -> Router:
    router = Router(name="admin.gateways.vpn")
    router.callback_query(GwSlotCB.filter(F.action == kb.VPN))(on_open)
    return router


__all__ = ["make_router"]
