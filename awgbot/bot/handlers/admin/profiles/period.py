"""period.py — «✏️ Период» профиля у администратора: дата начала, затем окончания, запись дат как есть.

Магических значений ввода нет: «➡️ Не менять» и «∞ Бессрочно» — кнопки под приглашением; «-» (оставить) и «0»
(бессрочно) текстом принимаются молча — прежняя привычка. Дата — стенные часы пояса показа (`Clock.parse_input`),
агенту уходит момент. Нынешнее окончание — конец, каким его показывает карточка (`Sub.end_shown`): у открытой
приостановки администратора записанного конца нет, а «не менять» не должно делать подписку бессрочной.

Приглашения — служебные сообщения диалога: после записи они и ввод убираются, экран правки — новым сообщением с
итогом первой строкой. Диалог закрывается до записи, как прежде: отказ записи — строкой итога на экране-контексте.
Кнопка под приглашением прошлого диалога (другого профиля или уже закрытого) — ответ устаревшей кнопки
(`bot/dialog.py`): чужую дату к открытому вводу не применяем. Шаг — в метке диалога и в данных кнопок: кнопка шага
начала на шаге окончания (двойной тап «Не менять» начала) — устаревшая. Кнопка окончания закрывает диалог после
чтения профиля и до записи — двойной тап пишет один раз, а отказ чтения диалог не закрывает. Ввод окончания берёт
диалог так же, до записи: второе сообщение, пришедшее вместе с первым, уходит мимо и не говорит ни «начала нет», ни
главной поверх итога первого. Тумблер «уведомить» — данные диалога, уходит аргументом `notify`.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import DatesSet, Sub
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import dialog, errors, reads, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.handlers.admin.profiles import common, notify
from awgbot.bot.keyboards.profiles import period as kb
from awgbot.bot.states import EditPeriod
from awgbot.bot.store import Db, content
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.profiles import period as words
from awgbot.render.textfmt.atoms import Toast, toast_cap

KEEP_TEXT: Final = "-"
NEVER_TEXT: Final = "0"
NEW_START: Final = "new_start"
# кнопка → шаг, на котором она стоит
BUTTONS: Final = {kb.action(kb.KEEP, kb.START): kb.START, kb.action(kb.KEEP, kb.END): kb.END,
                  kb.action(kb.NEVER, kb.END): kb.END}
STEPS: Final = {kb.START: EditPeriod.start.state, kb.END: EditPeriod.end.state}


def _kind(step: str) -> str:
    """Вид диалога дат на шаге `step`: метка меняется с шагом, кнопки прежнего шага гаснут."""
    return f"period:{step}"


async def _read(link: Link, profile: int) -> tuple[Profile, Sub]:
    """Профиль и его подписка одной пачкой; нет профиля — отказ `no_profile` наружу."""
    p, sub = reads.batch_ok(await link.batch(link.of(users_api.Api, "users").get.call(profile),
                                             link.of(subscription_api.Api, "subscription").get.call(profile)),
                            NO_PROFILE)
    return p, sub


async def _opened(message: Message, state: FSMContext, db: Db, link: Link, ctx: dict[str, Any],
                  ref: int | None = None) -> tuple[Profile, Sub] | None:
    """Профиль открытого диалога (или `ref`, прочитанный вызывающим раньше); пропал (или диалог без профиля) —
    диалог закрыт, главная, `None`."""
    if ref is None:
        ref = (await state.get_data()).get("client_id")
    try:
        if ref is not None:
            return await _read(link, int(ref))
    except RemoteError as e:
        if errors.why(e) != NO_PROFILE:
            raise
    await show.gone(message, db, state, ctx)
    return None


async def on_period(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    **_: Any) -> None:
    """Приглашение к дате начала на месте экрана правки; экран-контекст — он же."""
    n = callback_data.client_id
    try:
        p, sub = await _read(link, n)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await state.clear()
    await state.set_state(EditPeriod.start)
    await state.update_data({"ctx_kind": "edit", "ctx_ref": n, "client_id": n, notify.KEY: True})
    await dialog.opened(state, _kind(kb.START), n)
    place, mid = show.origin(cb)[1:]
    await show.edit(cb, db, words.start_prompt(clock, p.name, sub.start), kb.period_input_kb(n, end=False))
    await db.run(content.add, place, mid)
    await cb.answer()


async def _start_chosen(message: Message, db: Db, state: FSMContext, clock: Clock, p: Profile, sub: Sub,
                        start: Moment, via: CallbackQuery | None = None) -> None:
    """Начало принято — приглашение к окончанию: на месте кнопки или новым сообщением после ввода."""
    await state.update_data({NEW_START: start})
    await state.set_state(EditPeriod.end)
    n = int(p.id)
    await dialog.opened(state, _kind(kb.END), n)
    prompt = words.end_prompt(clock, p.name, sub.end_shown)
    markup = kb.period_input_kb(n, end=True, notify=await notify.notify_on(state))
    if via is not None:
        await show.edit(via, db, prompt, markup)
        return
    await show.ask_tracked(message, db, prompt, reply_markup=markup)


async def _end_chosen(message: Message, db: Db, state: FSMContext, link: Link, clock: Clock, p: Profile,
                      end: Moment | None, ctx: dict[str, Any]) -> None:
    data = await state.get_data()
    await state.clear()
    start = data.get(NEW_START)
    if start is None:
        await show.back_to_context(message, db, data, state=state, **ctx, note=words.PERIOD_NO_START)
        return
    try:
        got: DatesSet = await link.of(subscription_api.Api, "subscription").dates_put(
            int(p.id), Moment(str(start)), end, bool(data.get(notify.KEY, True)))
    except RemoteError as e:
        said = await errors.refused(message, e, common.GONE) if errors.why(e) in common.GONE else common.refusal_line(e)
        await show.back_to_context(message, db, data, state=state, **ctx, note=said)
        return
    await show.back_to_context(message, db, data, state=state, **ctx,
                               note=words.changed_note(clock, got.start, got.end))


async def on_start_input(message: Message, state: FSMContext, db: Db, link: Link, clock: Clock,
                         **ctx: Any) -> None:
    raw = (message.text or "").strip()
    await show.keep_input(db, message)
    read = await _opened(message, state, db, link, dict(ctx, link=link, clock=clock))
    if read is None:
        return
    p, sub = read
    if raw == KEEP_TEXT:
        if sub.start is None:
            await show.ask_tracked(message, db, words.PERIOD_NO_START)
            return
        start = sub.start
    else:
        parsed = clock.parse_input(raw)
        if parsed is None:
            await show.ask_tracked(message, db, words.PERIOD_BAD)
            return
        start = parsed
    await _start_chosen(message, db, state, clock, p, sub, start)


async def on_end_input(message: Message, state: FSMContext, db: Db, link: Link, clock: Clock, **ctx: Any) -> None:
    # профиль диалога — до первого ожидания: второе сообщение, пришедшее вместе с первым, иначе нашло бы данные уже
    # стёртыми и сказало бы «начала нет» или прислало главную поверх итога
    n = int((await state.get_data()).get("client_id") or 0)
    await dialog.alive(state, _kind(kb.END), n)
    raw = (message.text or "").strip()
    await show.keep_input(db, message)
    full = dict(ctx, link=link, clock=clock)
    read = await _opened(message, state, db, link, full, n)
    if read is None:
        return
    p, sub = read
    if raw == KEEP_TEXT:
        end = sub.end_shown
    elif raw == NEVER_TEXT:
        end = None
    else:
        end = clock.parse_input(raw)
        if end is None:
            await show.ask_tracked(message, db, words.PERIOD_BAD)
            return
    await dialog.claim(state, _kind(kb.END), n)             # как у кнопки окончания: закрыт до записи
    await _end_chosen(message, db, state, link, clock, p, end, full)


async def on_button(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    **ctx: Any) -> None:
    """«➡️ Не менять» / «∞ Бессрочно» под приглашением даты — вместо ввода. Кнопка под приглашением другого профиля
    (прошлое приглашение живёт в чате до конца ввода) или другого шага — диалог чужой."""
    n = callback_data.client_id
    step = BUTTONS[callback_data.action]
    if await state.get_state() not in STEPS.values():
        raise SkipHandler()             # шаг другого диалога, а метка периода от него осталась
    await dialog.alive(state, _kind(step), n)
    try:
        p, sub = await _read(link, n)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        await state.clear()
        return
    message = cb.message
    if not isinstance(message, Message):
        await cb.answer(Toast.stale, show_alert=True)
        return
    if step == kb.START:
        if sub.start is None:
            await cb.answer(toast_cap(words.PERIOD_NO_START), show_alert=True)
            return
        await _start_chosen(message, db, state, clock, p, sub, sub.start, via=cb)
        await cb.answer()
        return
    await dialog.claim(state, _kind(kb.END), n)        # окончание пишет: диалог закрыт до записи
    end = None if callback_data.action == kb.action(kb.NEVER, kb.END) else sub.end_shown
    await cb.answer()
    await _end_chosen(message, db, state, link, clock, p, end, dict(ctx, link=link, clock=clock))


async def on_toggle(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    **_: Any) -> None:
    """Перевернуть тумблер и перерисовать приглашение, на котором он стоит."""
    n = callback_data.client_id
    try:
        p, sub = await _read(link, n)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    end = await state.get_state() == EditPeriod.end.state
    on = not bool((await dialog.alive(state, _kind(kb.END if end else kb.START), n)).get(notify.KEY, True))
    prompt = words.end_prompt(clock, p.name, sub.end_shown) if end else words.start_prompt(clock, p.name, sub.start)
    await state.update_data({notify.KEY: on})
    await show.edit(cb, db, prompt, kb.period_input_kb(n, end=end, notify=on))
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.profiles.period")
    router.callback_query(ClientCB.filter(F.action == "edit_period"))(on_period)
    router.callback_query(ClientCB.filter(F.action.in_(frozenset(BUTTONS))))(on_button)
    router.callback_query(ClientCB.filter(F.action == "ntf_period"))(on_toggle)
    router.message(EditPeriod.start)(on_start_input)
    router.message(EditPeriod.end)(on_end_input)
    return router


__all__ = ["make_router"]
