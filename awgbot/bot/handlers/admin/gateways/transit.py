"""transit.py — вопрос «включить или выключить VPN за шлюзом» слоем над экраном VPN за шлюзом и его «да».

Вопрос несёт положение, которого хотят (`val`); кнопка прежнего выпуска без него устарела. Режим уже такой — вопрос не
открывается: так и сказано, экран перечитан. Без подсетей включать нечего — окно, как у «включить» самого экрана.
Связь подсетей вопрос называет, только когда она появится или пропадёт; свой резолвер — только при включении и только
когда известно, что его нет: служба хоста молчит — строки нет, а вопрос открывается.

«да» берёт диалог вопроса до вызова: второе касание устарело. Как шлюз узнает о режиме, решает канал слота, прочитанный
до действия: агент устарел — применится после обновления, не на связи — когда появится. Включили — команды роутеру,
выключили — экран VPN за шлюзом. Отказ со словами оставляет вопрос живым; связь с агентом оборвалась посреди — исход
неизвестен, экран перечитан, «не вышло» не говорится.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import NO_SLOT, Channel, Peers, Slot
from awgbot.bot import dialog, errors, outcome, reads, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.handlers.admin.gateways import common, router
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.keyboards.gateways import transit as keys
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.gateways import terms
from awgbot.render.gateways import transit as words
from awgbot.render.textfmt.atoms import is_long

ASK: Final = "gw_lan"                    # вид диалога вопроса; объект — слот
# у слота связи подсетей не будет при любом режиме: адреса в туннеле выключены, шлюз другой линии выпусков
_NEVER_LINKED: Final = frozenset({"off", "line"})
REFUSED: Final = {"lan_needed": terms.NETS_FIRST, "no_device": common.NO_DEVICE}


def _ctx(data: Mapping[str, Any], link: Link, clock: Clock) -> dict[str, Any]:
    return {**data, "link": link, "clock": clock}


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


async def on_ask(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                 **data: Any) -> None:
    slot, on = callback_data.slot, common.WANTED[callback_data.val]
    ctx, slots = _ctx(data, link, clock), _slots(link)
    try:
        got = await link.batch(slots.get.call(slot), slots.peers.call(slot), slots.list.call(),
                               link.of(resolver_api.Api, "resolver").users.call())
        row, peers, rows = reads.batch_ok(got[:3], NO_SLOT)
        users = common.far(got[3])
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
    if on and not row.lan_subnets:
        await errors.tell(cb, terms.NETS_FIRST)
        return
    alone = on and users is not None and users.mode == "public"
    layer = [*words.ask(terms.name(slot, str(row.name), str(row.label)), on), _linked(row, on, peers, rows),
             words.no_resolver(keys.resolver()) if alone else "", keys.answers(slot, on)]
    await state.clear()
    await dialog.opened(state, ASK, slot)
    await show.over(cb, db, kb.VPN_KIND, slot, [one for one in layer if one], ctx, state=state)
    await cb.answer()


def _applied(channel: Channel) -> words.Applied:
    """Устаревший агент режим не примет и на связи; прочий шлюз примет сам — сейчас или когда появится."""
    if channel.outdated:
        return "outdated"
    return "" if channel.online else "offline"


async def on_yes(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                 **data: Any) -> None:
    slot, on = callback_data.slot, common.WANTED[callback_data.val]
    ctx, slots = _ctx(data, link, clock), _slots(link)
    vpn = (kb.VPN_KIND, slot)
    try:
        async with dialog.acting(state, ASK, slot):
            row, channel = reads.batch_ok(await link.batch(slots.get.call(slot), slots.channel.call(slot)), NO_SLOT)
            was = row.lan_mode == on or not row.usable
            if not was:
                await slots.lan_mode(slot, on)
    except RemoteError as e:
        if common.gone(e):
            await common.lost(cb, db, e, state, ctx)
            return
        unsure = errors.unsure(e)
        if unsure is not None:
            errors.note(e, unsure)
            await state.clear()
            await outcome.done_here(cb, db, vpn, ctx, fail=errors.said(unsure), state=state)
            return
        await errors.refused(cb, e, REFUSED)
        return
    await state.clear()
    if not row.usable:
        await outcome.done_here(cb, db, vpn, ctx, fail=errors.said("gateway_line"), state=state)
    elif was:
        await outcome.done_here(cb, db, vpn, ctx, toast=words.ALREADY_ON if on else words.ALREADY_OFF, state=state)
    else:
        toast = words.done(on, _applied(channel))
        if on:
            await router.issue(cb, db, ctx, slot, toast=toast, alert=is_long(toast), state=state)
        else:
            await outcome.done_here(cb, db, vpn, ctx, toast=toast, alert=is_long(toast), trace=toast, state=state)


def make_router() -> Router:
    node = Router(name="admin.gateways.transit")
    wanted = frozenset(common.WANTED)
    node.callback_query(GwSlotCB.filter((F.action == kb.TRANSIT_ASK) & F.val.in_(wanted)))(on_ask)
    node.callback_query(GwSlotCB.filter((F.action == keys.YES) & F.val.in_(wanted)))(on_yes)
    return node


__all__ = ["ASK", "REFUSED", "make_router"]
