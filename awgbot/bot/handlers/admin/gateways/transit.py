"""transit.py — вопрос «включить или выключить VPN за шлюзом» слоем над экраном VPN за шлюзом и его «да».

Вопрос несёт положение, которого хотят (`val`); кнопка прежнего выпуска без него устарела. Режим уже такой — вопрос не
открывается: так и сказано, экран перечитан.

Включают с подсетью, в которой у шлюза есть адрес, — без него шлюз режима не применит, — и вопрос её называет: заданную
шлюзу первой, а не задана или шлюз не в ней — ту, где он стоит сам, если сервер её возьмёт. «другая» — ввод на том же
экране, после него тот же вопрос; шлюз свою не назвал — ввод сразу. Подсетей у слота несколько — «другой» нет: их список
правят в настройках шлюза. Записывает подсеть только «да», вместе с режимом: отмена ничего не меняет. Где стоит шлюз,
который не ответил, не узнать — верим человеку.

Связь подсетей вопрос называет, только когда она появится или пропадёт; свой резолвер — только при включении и только
когда известно, что его нет: служба хоста молчит — строки нет, а вопрос открывается.

«да» берёт диалог вопроса до вызова: второе касание устарело. Как шлюз узнает о режиме, решает канал слота, прочитанный
до действия: агент устарел — применится после обновления, не на связи — когда появится. Включили — команды роутеру,
выключили — экран VPN за шлюзом. Отказ со словами оставляет вопрос живым; связь с агентом оборвалась посреди — исход
неизвестен, экран перечитан, «не вышло» не говорится.
"""
from __future__ import annotations

import ipaddress
from collections.abc import Mapping, Sequence
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.gw.lan.model import Seat
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import LAN_REFUSED, NO_SLOT, Channel, Peers, Slot
from awgbot.bot import dialog, errors, outcome, reads, show, typed
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.gateways import entry, lannets
from awgbot.bot.handlers.admin.gateways import common, router
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.keyboards.gateways import transit as keys
from awgbot.bot.settings import section
from awgbot.bot.states import GatewayInput
from awgbot.bot.store import Db
from awgbot.bot.tg import answers
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.gateways import terms
from awgbot.render.gateways import transit as words
from awgbot.render.textfmt.atoms import is_long

ASK: Final = "gw_lan"                    # вид диалога вопроса; объект — слот
NET: Final = "gw_lan_net"                # подсеть, которую назвал вопрос
ADDR: Final = "gw_lan_addr"              # и адрес шлюза в ней: командам роутеру; пусто — не узнан
# у слота связи подсетей не будет при любом режиме: адреса в туннеле выключены, шлюз другой линии выпусков
_NEVER_LINKED: Final = frozenset({"off", "line"})
REFUSED: Final = {LAN_REFUSED: words.NET_STALE, "no_device": common.NO_DEVICE}


def _slots(link: Link) -> Any:
    return link.of(slots_api.Api, "slots")


def _linked(row: Slot, on: bool, peers: Peers, rows: Sequence[Slot]) -> str:
    """Строка связи подсетей. Включаемый слот соседей ещё не знает: ими станут пригодные шлюзы с VPN за шлюзом."""
    slot = int(row.id)
    if not on:
        return words.linked_off(terms.name(slot, str(row.name), str(row.label))) if peers.peers else ""
    if peers.off in _NEVER_LINKED:
        return ""
    names = [terms.name(int(s.id), str(s.name), str(s.label)) for s in rows if int(s.id) != slot and s.usable and s.lan_mode]
    return words.linked_on(names) if names else ""


def _name(row: Slot) -> str:
    return terms.name(int(row.id), str(row.name), str(row.label))


def _reads(link: Link, slot: int) -> list[Any]:
    """Чтения вопроса: слот, его соседи, все слоты, свой резолвер (его отказ вопросу не мешает)."""
    slots = _slots(link)
    return [slots.get.call(slot), slots.peers.call(slot), slots.list.call(), link.of(resolver_api.Api, "resolver").users.call()]


async def _seats(link: Link, slot: int) -> Sequence[Seat] | None:
    """Где шлюз стоит; не ответил — `None`."""
    got = await common.standing(link, slot)
    return None if got is None else got.seats


def _stands(seats: Sequence[Seat]) -> list[str]:
    return list(dict.fromkeys(str(s.net) for s in seats))


async def _own(link: Link, slot: int, seats: Sequence[Seat]) -> str:
    """Подсеть, в которой шлюз стоит сам, — первая, которую сервер возьмёт; нет такой — пусто."""
    if not seats:
        return ""
    kept = (await _slots(link).lan_check(slot, " ".join(_stands(seats)))).kept
    return str(kept[0]) if kept else ""


async def _with_net(link: Link, row: Slot) -> tuple[str, str, str]:
    """(подсеть, с которой включать, адрес шлюза в ней, почему с ней не включить); подсети не назвать — пусто."""
    slot, net = int(row.id), str(row.lan_subnets[0]) if row.lan_subnets else ""
    seats = await _seats(link, slot)
    if seats is None:
        return net, "", ""
    if len(row.lan_subnets) < 2 and not (net and common.seat_in(seats, net)):
        net = await _own(link, slot, seats)
    if not net:
        return "", "", ""
    addr = common.seat_in(seats, net)
    return net, addr, "" if addr else words.not_here(net, _stands(seats))


def _question(row: Slot, peers: Peers, rows: Sequence[Slot], users: Any, on: bool, net: str) -> list[str]:
    """Блоки вопроса; `net` — подсеть, с которой включают."""
    slot = int(row.id)
    alone = on and users is not None and users.mode == "public"
    lan = ""
    if on:
        fresh = [net] != [str(n) for n in row.lan_subnets[:1]]
        lan = words.local(net, keys.other(slot) if len(row.lan_subnets) < 2 else "", fresh and peers.off not in _NEVER_LINKED)
    title, *body = words.ask(_name(row), on)
    layer = [title, lan, *body, _linked(row, on, peers, rows), words.no_resolver(keys.resolver()) if alone else "",
             keys.answers(slot, on)]
    return [one for one in layer if one]


async def _open(state: FSMContext, slot: int, net: str, addr: str) -> None:
    await state.clear()
    await dialog.opened(state, ASK, slot)
    await state.update_data({NET: net, ADDR: addr})


async def on_ask(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                 **data: Any) -> None:
    slot, on = callback_data.slot, kb.WANTED[callback_data.val]
    ctx = dict(data, link=link, clock=clock)
    try:
        got = await link.batch(*_reads(link, slot))
        row, peers, rows = reads.batch_ok(got[:3], NO_SLOT)
        users = common.far(got[3])
        net, addr, wrong = await _with_net(link, row) if on and row.usable and not row.lan_mode else ("", "", "")
    except RemoteError as e:
        await common.lost(cb, db, e, state, ctx)
        return
    if not row.usable:
        await cb.answer(errors.toast("gateway_line"), show_alert=True)
        return
    if row.lan_mode == on:
        await outcome.done_here(cb, db, (kb.VPN_KIND, slot), ctx, toast=words.ALREADY_ON if on else words.ALREADY_OFF,
                                state=state)
        return
    if not answers.latest(cb):                         # шлюз отвечал долго, а человек уже нажал другое
        await cb.answer()
        return
    if wrong:                                          # подсетей несколько, первая не та: их список — в настройках шлюза
        await errors.tell(cb, f"{wrong}. {words.FIX_NETS}")
        return
    if on and not net:
        await typed.ask(cb, db, state, GatewayInput.value, _FIELD, _FIELD.name, (kb.VPN_KIND, slot),
                        words.net_ask(_name(row), True), ctx, door=kb.at(kb.VPN, slot).pack())
        return
    await _open(state, slot, net, addr)
    await show.over(cb, db, kb.VPN_KIND, slot, _question(row, peers, rows, users, on, net), ctx, state=state)
    await cb.answer()


# ── другая подсеть ───────────────────────────────────────────────────────────
async def _get(link: Link, slot: int) -> Slot:
    got: Slot = await _slots(link).get(slot)
    return got


def _net(text: str) -> str:
    """Одна подсеть; годится ли она, решает сервер."""
    if not text:
        raise section.Bad(words.NET_EMPTY)
    if len(text.replace(",", " ").replace(";", " ").split()) != 1:
        raise section.Bad(words.NET_ONE)
    try:
        return str(ipaddress.ip_network(text, strict=False))
    except ValueError:
        return text


async def _check(link: Link, slot: int, net: str) -> section.Marks:
    got = await _slots(link).lan_check(slot, net)
    if got.refused:
        raise section.Partly(terms.NOT_TAKEN, lannets.refused(got.refused), title=terms.NETS_TITLE)
    seats = await _seats(link, slot)
    if seats is not None and not common.seat_in(seats, net):
        raise section.Bad(words.not_here(net, _stands(seats)))
    return None


async def _asked(message: Message, ctx: Mapping[str, Any], slot: int, net: str) -> None:
    """Подсеть годится — тот же вопрос, уже с ней. Пока вводили, у шлюза стало несколько подсетей — вопрос о первой;
    режим уже включён или шлюз не годен — экран, каков он есть."""
    db, link, state = ctx["db"], ctx["link"], ctx["state"]
    data = {k: v for k, v in ctx.items() if k not in ("db", "state")}
    got = await link.batch(*_reads(link, slot))
    row, peers, rows = reads.batch_ok(got[:3], NO_SLOT)
    if not row.usable or row.lan_mode:
        await show.back_to_context(message, db, {"ctx_kind": kb.VPN_KIND, "ctx_ref": slot}, state=state, **data)
        return
    net = str(row.lan_subnets[0]) if len(row.lan_subnets) > 1 else net
    await _open(state, slot, net, common.seat_in(await _seats(link, slot), net))
    await show.over_typed(message, db, kb.VPN_KIND, slot, _question(row, peers, rows, common.far(got[3]), True, net), data,
                          state=state)


_FIELD: Final = entry.declare(entry.Entry(kb.IN_LAN, kb.VPN_KIND, kb.VPN, terms.LAN, _get,
                                          lambda row: words.net_ask(_name(row), False), _net, _check, then=_asked))


def _applied(channel: Channel) -> words.Applied:
    """Устаревший агент режим не примет и на связи; прочий шлюз примет сам — сейчас или когда появится."""
    if channel.outdated:
        return "outdated"
    return "" if channel.online else "offline"


async def on_yes(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                 **data: Any) -> None:
    slot, on = callback_data.slot, kb.WANTED[callback_data.val]
    ctx, slots = dict(data, link=link, clock=clock), _slots(link)
    vpn = (kb.VPN_KIND, slot)
    try:
        async with dialog.acting(state, ASK, slot) as held:
            row, channel = reads.batch_ok(await link.batch(slots.get.call(slot), slots.channel.call(slot)), NO_SLOT)
            was = row.lan_mode == on or not row.usable
            if not was:
                await (slots.lan_mode(slot, on, str(held[NET])) if on else slots.lan_mode(slot, on))
    except RemoteError as e:
        if not await common.refused(cb, db, state, ctx, e, vpn):
            await errors.refused(cb, e, REFUSED)           # вопрос жив: причина — окном над ним
        return
    await state.clear()
    if not row.usable:
        await outcome.done_here(cb, db, vpn, ctx, fail=errors.said("gateway_line"), state=state)
    elif was:
        await outcome.done_here(cb, db, vpn, ctx, toast=words.ALREADY_ON if on else words.ALREADY_OFF, state=state)
    else:
        toast = words.done(on, _applied(channel))
        if on:
            action = kb.ROUTER_ON if row.lan_subnets else kb.ROUTER_NET
            await router.issue(cb, db, ctx, slot, action=action, addr=str(held[ADDR]), toast=toast, alert=is_long(toast), state=state)
        else:
            await outcome.done_here(cb, db, vpn, ctx, toast=toast, alert=is_long(toast), trace=toast, state=state)


def make_router() -> Router:
    node = Router(name="admin.gateways.transit")
    wanted = frozenset(kb.WANTED)
    node.callback_query(GwSlotCB.filter((F.action == kb.TRANSIT_ASK) & F.val.in_(wanted)))(on_ask)
    node.callback_query(GwSlotCB.filter((F.action == keys.YES) & F.val.in_(wanted)))(on_yes)
    return node


__all__ = ["ASK", "REFUSED", "make_router"]
