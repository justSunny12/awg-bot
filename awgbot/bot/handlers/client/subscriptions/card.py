"""card.py — экран «💳 Подписка» (вид `sub` реестра экранов): кнопка главной, ссылка `/start sub` и кнопка
уведомления.

Что считается решением о предмете, бот не повторяет: истекла ли, предупреждали ли, можно ли поставить и снять паузу —
`subscription.get` (скрытую от пользователя паузу администратора агент не отдаёт), блокировка с уведомлением — среди
видимых причин `blocks.profile`. Бот считает только показ: сколько дней идущей паузы прошло.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Closure
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Seat
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Subject
from awgbot.agent.subscription.model import Pause, Rules, Sub
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Usage
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import errors, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import Menu, NoteCB
from awgbot.bot.handlers.client.main import rf_state
from awgbot.bot.handlers.client.subscriptions import common
from awgbot.bot.keyboards.subscriptions import card as kb
from awgbot.bot.middleware import CLIENT
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.subscriptions import card as words
from awgbot.render.timeutil import ceil_days


def _pausing(clock: Clock, pause: Pause | None) -> words.Pausing | None:
    if pause is None:
        return None
    reserved = int(pause.reserved_days)
    return words.Pausing(own=pause.mode == "user", since=pause.since, until=pause.until,
                         used=min(max(0, ceil_days(clock.elapsed(pause.since))), reserved), reserved=reserved)


async def parts(link: Link, clock: Clock, profile: int) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, клавиатура) экрана; профиля нет — отказ `no_profile` наружу."""
    sub_api = common.api(link)
    got: list[Any] = reads.batch_ok(await link.batch(
        sub_api.get.call(profile), sub_api.rules.call(), link.of(traffic_api.Api, "traffic").month.call(profile),
        link.of(devices_api.Api, "devices").seats.call(profile),
        link.of(blocks_api.Api, "blocks").profile.call(profile),
        link.of(routing_api.Api, "routing").subject.call(profile)), NO_PROFILE)
    sub: Sub = got[0]
    rules: Rules = got[1]
    usage: Usage = got[2]
    seat: Seat = got[3]
    closure: Closure = got[4]
    subject: Subject = got[5]
    facts = words.Facts(kind=sub.kind, start=sub.start, end=sub.end_shown, expired=sub.status == "expired",
                        left_s=int(sub.left_s), warned=sub.warned, pausing=_pausing(clock, sub.pause),
                        balance=int(sub.pause_balance), blocked="admin_notified" in closure.reasons)
    text = words.card(clock, facts, month_days=int(rules.pause_month_days), year_days=int(rules.pause_total_days),
                      terms=words.terms_line(int(usage.limit), int(seat.limit), bool(rf_state(subject))))
    return text, kb.card_kb(profile, can_pause=sub.can_pause, can_resume=sub.can_resume)


async def _screen(ref: int, *, who: Who, link: Link, clock: Clock, **_: Any) -> screens.Parts | None:
    """Вид `sub`: подписка смотрящего; профиля нет — экрана нет (вызывающий покажет главную)."""
    try:
        return await parts(link, clock, common.own(who))
    except RemoteError as e:
        if errors.why(e) != NO_PROFILE:
            raise
        return None


screens.register(common.CARD, _screen, role=CLIENT)


async def on_open(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock,
                  **_: Any) -> None:
    """«💳 Подписка» главной: экран на месте, прежний диалог закрыт."""
    try:
        shown = await parts(link, clock, common.own(who))
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await state.clear()
    await show.edit(cb, db, *shown)
    await cb.answer()


async def on_note(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock,
                  **_: Any) -> None:
    """«💳 Подписка» уведомления: его кнопки гаснут, экран — новым живым меню, прежний диалог закрыт: приглашение к
    вводу погаснет вместе с прежним меню, и число, присланное после, паузу бы не поставило. Экран собирается раньше:
    отказ оставляет уведомление с кнопкой — повтор нажатия возможен."""
    try:
        shown = await parts(link, clock, common.own(who))
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await state.clear()
    bot, place, mid = show.origin(cb)
    await show.dim(bot, place.chat, mid)
    await cb.answer()
    await show.send_menu_to(bot, db, place, *shown)


def make_router() -> Router:
    router = Router(name="client.subscriptions.card")
    router.callback_query(Menu.filter(F.action == "info"))(on_open)
    router.callback_query(NoteCB.filter(F.kind == "sub"))(on_note)
    return router


__all__ = ["make_router", "parts"]
