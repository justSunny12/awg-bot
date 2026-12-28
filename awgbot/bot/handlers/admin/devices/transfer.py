"""transfer.py — «🔀 Передать» у администратора: перенос устройства в другой профиль (от «без владельца», между
профилями, себе и от себя) и «➕ Слот и передать», когда мест у профиля нет, — слоем над выбором.

Куда можно — `devices.move_targets` (профили-владельцы, кроме нынешнего, порядком списка администратора, и есть ли у них
место); некуда — всплывашка. Экран выбора открывает диалог (метка — вид и номер устройства), он помнит прежнего владельца
и имена профилей — итогу: между действием и показом бот агента не читает. Перенос исполняется только из диалога; мест
нет — агент отказывает (`no_seat`), и слой спрашивает про слот, а диалог остаётся; «Отмена» — обратно к выбору. Исход
неизвестен (`errors.unsure`) — карточка, прочитанная заново, с этой причиной; диалог закрыт: повтор добавил бы место ещё
раз. «➕ Слот и передать» — одно действие: место прибавляет сам перенос под замком агента (`add_slot`), поэтому двойное
касание и предел, изменённый между вопросом и ответом, второго места не добавят. Уведомления получателю, донору и
держателю — агент.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_SEAT, OWN_DEVICE, Target
from awgbot.bot import dialog, errors, outcome, paging, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import DeviceCB, ReassignCB
from awgbot.bot.devices import card, read
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.keyboards.devices import transfer as kb
from awgbot.bot.middleware import gateways_of
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import profile as profile_words
from awgbot.render.clock import Clock
from awgbot.render.devices import terms
from awgbot.render.devices import transfer as words
from awgbot.render.textfmt.atoms import is_long, toast_cap
from awgbot.render.textfmt.fit import Step

KIND: Final = "adm_dev_move"        # вид диалога переноса
FROM: Final = "from"                # прежний владелец — итогу
TO: Final = "to"                    # номер профиля → его имя — итогу и вопросу про слот
REFUSED: Final = {**common.REFUSED, **common.PROFILE_GONE, OWN_DEVICE: words.ALREADY_THERE}


def _names(who: Who, targets: list[Target]) -> dict[str, str]:
    mine = int(who.profile or 0)
    return {str(int(t.profile)): profile_words.title(t.name, admin=int(t.profile) == mine) for t in targets}


def _from(s: card.Seen) -> str:
    return {"nobody": words.FROM_NOBODY, "mine": words.FROM_MINE, "profile": str(s.parties.owner.name)}[s.whose]


def _screen(s: card.Seen, who: Who, place: Place, gateways: bool) -> screens.Parts:
    """Выбор профиля; `s` прочитано вместе с `move_targets`; `gateways` — «🛰» в панели."""
    targets: list[Target] = s.more[0]
    names = _names(who, targets)
    chunk, cur, total = paging.cut(targets, paging.page_of(place, kb.SCREEN, s.id))
    rows = [(kb.to(s.id, int(t.profile), names[str(int(t.profile))]), words.room(free=t.free)) for t in chunk]
    return words.move((*card.above(s), Step(words.STEP)), _from(s), rows, kb.turns(s.id, cur, total), at=(cur, total)), card.under(s, gateways)


async def on_ask(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                 gateways: bool = False, **_: Any) -> None:
    """Выбор профиля на месте карточки, листание и «Отмена» вопроса про слот; некуда — всплывашка, карточка на месте."""
    n = callback_data.device_id
    s = await card.pressed(cb, link, who, n, link.of(devices_api.Api, "devices").move_targets.call(n))
    if s is None:
        return
    if not s.more[0]:
        await errors.tell(cb, terms.NO_TARGETS)
        return
    await state.clear()
    await dialog.opened(state, KIND, n)
    await state.update_data({FROM: _from(s), TO: _names(who, s.more[0])})
    await show.edit(cb, db, *_screen(s, who, show.origin(cb)[1], gateways))
    await cb.answer()


async def _slot(cb: CallbackQuery, who: Who, db: Db, link: Link, name: str, n: int, p: int, data: dict[str, Any]) -> None:
    """Мест у профиля нет — спросить про слот; диалог переноса остаётся открытым."""
    devices = link.of(devices_api.Api, "devices")
    s = await card.pressed(cb, link, who, n, devices.move_targets.call(n), devices.seats.call(p))
    if s is None:
        return
    seat = s.more[1]
    await show.over(cb, db, common.CARD, n, (words.slot(name, int(seat.used), int(seat.limit)), kb.slot(n, p)), data,
                    _screen(s, who, show.origin(cb)[1], gateways_of(data)))
    await cb.answer()


async def _move(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, data: dict[str, Any], n: int, p: int, *,
                slot: bool, **ctx: Any) -> None:
    ctx = dict(ctx, who=who, link=link)
    opened = await dialog.alive(state, KIND, n)
    to = str(dict(opened.get(TO) or {}).get(str(p), ""))
    try:
        async with dialog.acting(state, KIND, n):
            await link.of(devices_api.Api, "devices").move(n, p, slot)
    except RemoteError as e:
        if errors.why(e) == NO_SEAT and not slot:
            await _slot(cb, who, db, link, to, n, p, data)
            return
        unsure = errors.unsure(e)
        if unsure is None:
            await read.refused(cb, e, REFUSED)
            return
        errors.note(e, unsure)
        await state.clear()
        await outcome.done_here(cb, db, (common.CARD, n), data, fail=errors.said(unsure), trace=errors.line(unsure),
                                state=state, **ctx)
        return
    await state.clear()
    said = words.moved(str(opened.get(FROM) or ""), to)
    await outcome.done_here(cb, db, (common.CARD, n), data, toast=toast_cap(said), alert=is_long(said), state=state, **ctx)


async def on_go(cb: CallbackQuery, callback_data: ReassignCB, state: FSMContext, who: Who, db: Db, link: Link,
                clock: Clock, **data: Any) -> None:
    """Профиль выбран (`go`) или место прибавляется вместе с переносом (`slot_yes`)."""
    await _move(cb, state, who, db, link, data, callback_data.device_id, callback_data.client_id,
                slot=callback_data.stage == kb.WITH_SLOT, clock=clock)


def make_router() -> Router:
    router = Router(name="admin.devices.transfer")
    router.callback_query(DeviceCB.filter(F.action == "reassign"))(on_ask)
    router.callback_query(ReassignCB.filter(F.stage.in_((kb.GO, kb.WITH_SLOT))))(on_go)
    return router


__all__ = ["make_router"]
