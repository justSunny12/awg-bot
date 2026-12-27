"""card.py — карточка устройства пользователя и гостя (вид `dev` реестра): своё, своё переданное другу, от друга; кнопка
списка, кнопка прежнего образца «Данные для подключения», ссылка `/start dev-<n>`, «Отмена» слоёв над ней; на месте
карточки же — «🔓 Разблокировать» (снятие своей блокировки) и доступ через шлюзы, одним касанием.

Какая карточка — по самому устройству глазами смотрящего (`common.whose`). Причины закрытия — видимые смотрящему
(`Closure.reasons`): тихую блокировку и скрытую паузу администратора агент ему не отдаёт. Снятие своей блокировки —
одно действие: снимать нечего (своей нет — осталась, может быть, только скрытая) — `Blocked.changed` ложно, и слова
одни на оба случая, иначе отказ выдал бы скрытую причину. Повтор снятия безвреден — перезапись.
"""
from __future__ import annotations

from html import escape
from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Blocked
from awgbot.agent.devices.model import NO_DEVICE
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import NOT_ALLOWED, DeviceSwitch
from awgbot.bot import dialog, errors, outcome, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import BlockCB, DeviceCB, FriendCB
from awgbot.bot.devices import issue, read
from awgbot.bot.handlers.client.devices import common
from awgbot.bot.keyboards.devices import card as kb
from awgbot.bot.middleware import CLIENT, INVITED
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import device_label
from awgbot.render.clock import Clock
from awgbot.render.devices import card as words
from awgbot.render.panel.client import RF_BUTTON
from awgbot.render.rfaccess.terms import UNAVAILABLE

OPEN = ("open", "connect_menu")     # нажатие в списке и «Данные для подключения» прежнего образца


def _facts(s: common.Seen) -> words.Facts:
    d, u = s.device, s.usage
    reasons = frozenset(s.closure.reasons)
    rf = s.switch.on if s.whose == "own" and s.switch is not None and s.switch.allowed and not s.switch.gateway else None
    return words.Facts(name=issue.title(d), icon=device_label.icon(gateway=d.gateway, reasons=reasons,
                                                                   handover=d.handover, online=u.online),
                       online=u.online, seen=u.last_handshake, used=int(u.month.rx) + int(u.month.tx),
                       limit=int(u.limit), profile_limit=int(u.profile_limit), reasons=reasons, handover=d.handover,
                       keyed=d.keyed, rf=rf, rf_used=int(u.rf_month.rx) + int(u.rf_month.tx))


async def parts(link: Link, clock: Clock, who: Who, n: int, s: common.Seen | None = None) -> screens.Parts:
    """(текст, панель) карточки; устройства нет или оно не твоё — отказ наружу. `s` — уже прочитанное: карточка —
    хозяин слоя, и второй раз ради него не читается."""
    if s is None:
        s = await common.seen(link, who, n)
    f = _facts(s)
    mine = common.OWN_BLOCK in f.reasons
    steps, under = common.steps(who, "devices"), common.under(who, at_root=False)
    if s.whose == "own":
        rows = kb.own(n, common.gen_row(who, n) if f.keyed else [], transfer=f.keyed and not f.handover, unblock=mine)
        return words.own(steps, clock, f, rows, tune=kb.tune(n), switch=kb.switch(n, bool(f.rf)), again=kb.again(n)), under
    if s.whose == "lent" and s.parties.holder is not None:
        return words.lent(steps, clock, f, kb.lent(n), reads.person(s.parties.holder), tune=kb.tune(n)), under
    return words.held(steps, clock, f, kb.held(n, common.gen_row(who, n), unblock=mine), reads.person(s.parties.owner)), under


async def _screen(ref: int, *, who: Who, link: Link, clock: Clock, **_: Any) -> screens.Parts | None:
    """Вид `dev`: устройства нет или оно не твоё — экрана нет (вызывающий покажет главную)."""
    try:
        return await parts(link, clock, who, ref)
    except RemoteError as e:
        if read.gone(e):
            return None
        raise


for _role in (CLIENT, INVITED):
    screens.register(common.CARD, _screen, role=_role)


async def _open(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock, n: int) -> None:
    try:
        shown = await parts(link, clock, who, n)
    except RemoteError as e:
        await read.refused(cb, e, common.GONE)
        return
    await state.clear()
    await show.edit(cb, db, *shown)
    await cb.answer()


async def on_open(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                  clock: Clock, **_: Any) -> None:
    """Карточка на месте сообщения, прежний диалог закрыт."""
    await _open(cb, state, who, db, link, clock, callback_data.device_id)


async def on_friend(cb: CallbackQuery, callback_data: FriendCB, state: FSMContext, who: Who, db: Db, link: Link,
                    clock: Clock, **_: Any) -> None:
    """Карточка у гостя — те же кнопки его данными."""
    await _open(cb, state, who, db, link, clock, callback_data.device_id)


async def on_unblock(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, who: Who, db: Db, link: Link,
                     clock: Clock, **data: Any) -> None:
    """«🔓 Разблокировать»: своя блокировка снята — карточка на месте и всплывашка; снимать нечего — отказ. Второе
    касание, пока идёт первое, молчит: оно сказало бы «ты не блокировал» поверх удачи."""
    n = callback_data.ref
    try:
        async with dialog.pressing(state, show.origin(cb)[2]):
            if (await common.seen(link, who, n)).whose == "lent":
                # отданным управляет держатель: причина «своя блокировка» у них общая, и нажатие сняло бы его
                await errors.tell(cb, common.GONE[NO_DEVICE])
                return
            done: Blocked = await link.of(blocks_api.Api, "blocks").device_unblock(n, [common.OWN_BLOCK])
            if not done.changed:
                await cb.answer(words.NOT_BLOCKED, show_alert=True)
                return
            await outcome.done_here(cb, db, lambda: parts(link, clock, who, n), data, toast=words.UNBLOCKED,
                                    trace=escape(words.UNBLOCKED, quote=False), state=state, who=who, link=link,
                                    clock=clock)
    except dialog.Taken:
        await cb.answer()
    except RemoteError as e:
        await read.refused(cb, e, common.REFUSED)


async def on_rf(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                clock: Clock, **data: Any) -> None:
    """«включить» / «выключить» у доступа через шлюзы: в кнопке — чего хотят, повтор безвреден. Пропавшее устройство
    агент молча пропускает — тогда спрашиваем, есть ли оно."""
    n, on = callback_data.device_id, callback_data.action == "rf_on"
    try:
        if not await link.of(routing_api.Api, "routing").subject_put(int(who.profile or 0), [DeviceSwitch(device=n, on=on)]):
            await read.device(link, n)
    except RemoteError as e:
        await read.refused(cb, e, {**common.REFUSED, NOT_ALLOWED: UNAVAILABLE})
        return
    await state.clear()
    await outcome.done_here(cb, db, lambda: parts(link, clock, who, n), data, toast=words.rf_said(on), mark=RF_BUTTON,
                            trace=words.rf_said(on), state=state, who=who, link=link, clock=clock)


def make_router() -> Router:
    router = Router(name="client.devices.card")
    router.callback_query(DeviceCB.filter(F.action.in_(OPEN)))(on_open)
    router.callback_query(FriendCB.filter(F.action.in_(OPEN)))(on_friend)
    router.callback_query(DeviceCB.filter(F.action.in_(("rf_on", "rf_off"))))(on_rf)
    router.callback_query(BlockCB.filter((F.target == "dev") & (F.action == "menu_unblock")))(on_unblock)
    return router


__all__ = ["make_router", "parts"]
