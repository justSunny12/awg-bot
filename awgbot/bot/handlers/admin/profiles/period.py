"""period.py — период профиля у администратора: дата начала, затем окончания, слоями над карточкой; запись дат как есть.

«➡️ Не менять» и «∞ Бессрочно» — кнопки слоя; «-» (оставить) и «0» (бессрочно) текстом принимаются молча. Дата — стенные
часы пояса показа (`Clock.parse_input`), агенту уходит момент. Нынешнее окончание — конец, каким его показывает карточка
(`Sub.end_shown`): у открытой приостановки администратора записанного конца нет, а «не менять» не должно делать подписку
бессрочной.

Слой — диалог (`bot/dialog.py`), его метка несёт шаг: кнопка прежнего шага, другого профиля или закрытого слоя —
устаревшая. Окончание берёт диалог до записи: двойное касание и второе сообщение, пришедшее вместе с первым, пишут один
раз. Даты — перезапись, повтор безвреден: отказ записи оставляет слой живым. Тумблер «уведомить» — данные диалога.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import DatesSet, Sub
from awgbot.bot import dialog, errors, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.handlers.admin.profiles import common, notify
from awgbot.bot.keyboards.profiles import period as kb
from awgbot.bot.keyboards.profiles.terms import CARD
from awgbot.bot.middleware import arrows_of, gateways_of
from awgbot.bot.profiles import card
from awgbot.bot.states import EditPeriod
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.profiles import terms
from awgbot.render.profiles import period as words
from awgbot.render.textfmt.atoms import toast_cap

KEEP_TEXT: Final = "-"
NEVER_TEXT: Final = "0"
NEW_START: Final = "new_start"
# кнопка → шаг, на котором она стоит
BUTTONS: Final = {kb.action(kb.KEEP, kb.START): kb.START, kb.action(kb.KEEP, kb.END): kb.END,
                  kb.action(kb.NEVER, kb.END): kb.END}
STEPS: Final = {kb.START: EditPeriod.start, kb.END: EditPeriod.end}


def _kind(step: str) -> str:
    """Вид диалога на шаге `step`: метка меняется с шагом, кнопки прежнего шага гаснут."""
    return f"period:{step}"


def _layer(clock: Clock, n: int, sub: Sub, step: str, *, on: bool) -> tuple[str, ...]:
    said = words.start(clock, sub.start) if step == kb.START else words.end(clock, sub.end_shown)
    return *said, kb.row(n, step, notify=on)


def _sub(link: Link) -> Any:
    return link.of(subscription_api.Api, "subscription")


async def _step(state: FSMContext) -> str:
    """Шаг открытого слоя; открыт не он — нажатие и ввод уходят дальше."""
    now = await state.get_state()
    found = next((step for step, at in STEPS.items() if at.state == now), None)
    if found is None:
        raise SkipHandler()
    return found


async def _to(state: FSMContext, step: str, n: int) -> None:
    await state.set_state(STEPS[step])
    await dialog.opened(state, _kind(step), n)


async def on_period(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    **data: Any) -> None:
    """«изменить» у строки «Период» и «✏️ Период» бессрочной: шаг начала."""
    s = await card.pressed(cb, callback_data.client_id, state, db, link, clock, data)
    if s is None:
        return
    await state.clear()
    await notify.reset_notify(state)
    await _to(state, kb.START, s.id)
    await show.ask_over(cb, db, state, _layer(clock, s.id, s.sub, kb.START, on=True), CARD, s.id, data,
                        card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
    await cb.answer()


async def on_toggle(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    **data: Any) -> None:
    n = callback_data.client_id
    step = await _step(state)
    s = await card.pressed(cb, n, state, db, link, clock, data)
    if s is None:
        return
    on = await notify.flipped(state, _kind(step), n)
    await show.ask_over(cb, db, state, _layer(clock, n, s.sub, step, on=on), CARD, n, data,
                        card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
    await cb.answer()


async def on_button(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    **data: Any) -> None:
    """«➡️ Не менять» и «∞ Бессрочно» — вместо ввода."""
    n, step = callback_data.client_id, BUTTONS[callback_data.action]
    if await _step(state) != step:
        raise SkipHandler()
    await dialog.alive(state, _kind(step), n)
    s = await card.pressed(cb, n, state, db, link, clock, data)
    if s is None:
        return
    if step == kb.END:
        never = callback_data.action == kb.action(kb.NEVER, kb.END)
        await _pressed_end(cb, n, None if never else s.sub.end_shown, state, db, link, clock, data)
        return
    if s.sub.start is None:
        await cb.answer(toast_cap(words.NO_START), show_alert=True)
        return
    memo = await dialog.claim(state, _kind(kb.START), n)
    await state.update_data({NEW_START: s.sub.start})
    await _to(state, kb.END, n)
    await show.ask_over(cb, db, state, _layer(clock, n, s.sub, kb.END, on=notify.of(memo)), CARD, n, data,
                        card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
    await cb.answer()


async def _put(link: Link, n: int, end: Moment | None, opened: dict[str, Any]) -> DatesSet:
    got: DatesSet = await _sub(link).dates_put(n, Moment(str(opened[NEW_START])), end, notify.of(opened))
    return got


async def _pressed_end(cb: CallbackQuery, n: int, end: Moment | None, state: FSMContext, db: Db, link: Link, clock: Clock,
                       data: dict[str, Any]) -> None:
    try:
        async with dialog.acting(state, _kind(kb.END), n) as opened:
            got = await _put(link, n, end, opened)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await state.clear()
    said = words.changed_toast(clock, got.start, got.end)
    await outcome.done_here(cb, db, (CARD, n), data, toast=said, mark=terms.PERIOD, trace=said, state=state,
                            link=link, clock=clock)


async def _typed(message: Message, step: str, state: FSMContext, db: Db, link: Link,
                 ctx: dict[str, Any]) -> tuple[int, dict[str, Any], Sub] | None:
    """Ввод шага `step`: (профиль, данные диалога, подписка); чужой диалог — дальше, профиля не стало — причина на
    главной и `None`."""
    n = await common.asked(state)
    memo = await dialog.alive(state, _kind(step), n)
    await show.keep_input(db, message)
    try:
        sub: Sub = await _sub(link).get(n)
    except RemoteError as e:
        await common.lost(message, db, state, e, ctx)
        return None
    return n, memo, sub


async def on_start_input(message: Message, state: FSMContext, db: Db, link: Link, clock: Clock, **ctx: Any) -> None:
    full: dict[str, Any] = dict(ctx, link=link, clock=clock)
    read = await _typed(message, kb.START, state, db, link, full)
    if read is None:
        return
    n, memo, sub = read
    raw = (message.text or "").strip()
    start = sub.start if raw == KEEP_TEXT else clock.parse_input(raw)
    if start is None:
        await show.back_to_context(message, db, memo, fail=words.NO_START if raw == KEEP_TEXT else words.BAD,
                                   again=_layer(clock, n, sub, kb.START, on=notify.of(memo)), state=state, **full)
        return
    await dialog.claim(state, _kind(kb.START), n)
    await state.update_data({NEW_START: start})
    await _to(state, kb.END, n)
    await show.ask_typed(message, db, CARD, n, _layer(clock, n, sub, kb.END, on=notify.of(memo)), full, state=state)


async def on_end_input(message: Message, state: FSMContext, db: Db, link: Link, clock: Clock, **ctx: Any) -> None:
    full: dict[str, Any] = dict(ctx, link=link, clock=clock)
    read = await _typed(message, kb.END, state, db, link, full)
    if read is None:
        return
    n, memo, sub = read
    raw = (message.text or "").strip()
    never = raw == NEVER_TEXT
    end = None if never else sub.end_shown if raw == KEEP_TEXT else clock.parse_input(raw)
    if end is None and not never and raw != KEEP_TEXT:
        await show.back_to_context(message, db, memo, fail=words.BAD,
                                   again=_layer(clock, n, sub, kb.END, on=notify.of(memo)), state=state, **full)
        return
    try:
        async with dialog.acting(state, _kind(kb.END), n) as opened:
            await _put(link, n, end, opened)
    except RemoteError as e:
        await common.lost(message, db, state, e, full)
        return
    await state.clear()
    await show.back_to_context(message, db, memo, mark=terms.PERIOD, state=state, **full)


def make_router() -> Router:
    router = Router(name="admin.profiles.period")
    router.callback_query(ClientCB.filter(F.action == "edit_period"))(on_period)
    router.callback_query(ClientCB.filter(F.action.in_(frozenset(BUTTONS))))(on_button)
    router.callback_query(ClientCB.filter(F.action == kb.TOGGLE))(on_toggle)
    router.message(EditPeriod.start)(on_start_input)
    router.message(EditPeriod.end)(on_end_input)
    return router


__all__ = ["make_router"]
