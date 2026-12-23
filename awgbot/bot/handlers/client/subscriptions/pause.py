"""pause.py — «⏸️ Пауза» пользователя: сколько дней (пресет ставит паузу сразу, «✏️ Другое» — ввод), постановка,
итог первой строкой экрана подписки и аварийный код отдельным сообщением.

Выбор дней — диалог (`bot/dialog.py`): двойной тап ставит паузу один раз, кнопки прежнего экрана отвечают как
устаревшие. Можно ли поставить, решает агент (`Sub.can_pause`, отказ `no_pause`); почему нельзя — по самой подписке,
прочитанной после отказа: срок вышел, дней нет или пауза уже идёт. Больше счёта агент не даёт — берёт, сколько есть.

Код выпускает второе действие — после паузы, если выйти из неё письмом можно (`resume_where`, прочитан до паузы).
Экран выбора в этом случае не предупреждал, что бот станет недоступен, поэтому несостоявшийся код молчанием не
кончается: пауза стоит, и человеку говорится, что письмом её не снять. Так же — когда ответ о паузе потерялся (агент
её записал, а человек увидел «нет ответа» и повторил): своя пауза уже идёт — вместе с отказом выпускается и код; и
когда выход письмом выключили, пока человек выбирал дни: что ему обещал экран, помнит диалог (`BY_MAIL`). Сообщение
с кодом не ушло — повторяется с отступом (`tg/send.persist`): второй раз такой код не показать.
Сообщение с кодом — со «Скрыть» и, как все такие, живёт до суток.
"""
from __future__ import annotations

import logging
from typing import Any, Final

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import Who
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.notify.mail.model import ResumeWhere
from awgbot.agent.subscription.model import NO_PAUSE, Paused, Rules, Sub
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import dialog, errors, outcome, reads, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import PauseCB
from awgbot.bot.handlers.client.subscriptions import card, common
from awgbot.bot.inputs import parse_uint
from awgbot.bot.keyboards.common import hide_only
from awgbot.bot.keyboards.subscriptions import pause as kb
from awgbot.bot.place import Place
from awgbot.bot.states import PauseDays
from awgbot.bot.store import Db
from awgbot.bot.tg import pace
from awgbot.bot.tg import send as tg
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.subscriptions import pause as words
from awgbot.render.textfmt.atoms import Toast, fail, toast_cap

log = logging.getLogger(__name__)

PAUSE: Final = "pause"                 # вид диалога выбора дней
BY_MAIL: Final = "by_mail"             # экран выбора обещал выход письмом: предупреждения о Telegram не было


async def _ready(link: Link, profile: int) -> tuple[Sub, ResumeWhere]:
    """Подписка и выход письмом — одной пачкой."""
    got = reads.batch_ok(await link.batch(common.api(link).get.call(profile),
                                          link.of(mail_api.Api, "notify.mail").resume_where.call()), NO_PROFILE)
    return got[0], got[1]


def _spent(sub: Sub) -> bool:
    """Паузы нет, срок есть, а дней на счету нет."""
    return sub.pause is None and sub.end_shown is not None and sub.pause_balance <= 0


def _why(sub: Sub) -> tuple[str, bool]:
    """(почему поставить нельзя, окном ли) — нажатию. Прочее — кнопка прежнего сообщения: пауза уже идёт, подписка
    бессрочная."""
    if sub.status == "expired":
        return words.EXPIRED, True
    if _spent(sub):
        return (words.NO_DAYS_YEAR, True) if sub.kind == "year" else (words.NO_DAYS, False)
    return Toast.stale, True


async def _why_note(link: Link, sub: Sub) -> str:
    """Почему поставить нельзя — вводу, итогом первой строкой экрана подписки."""
    if sub.status == "expired":
        return fail(words.EXPIRED)
    if _spent(sub):
        rules: Rules = await common.api(link).rules()
        return fail(words.no_days(int(rules.pause_month_days), int(rules.pause_total_days)))
    return fail(words.UNAVAILABLE)


async def _code(bot: Bot, place: Place, link: Link, profile: int, where: ResumeWhere, promised: bool) -> None:
    """Аварийный код — отдельным сообщением: его надо сохранить. Выхода письмом нет, а экран выбора его обещал
    (`promised`) — что письмом паузу не снять."""
    if not where.enabled and not promised:
        return
    text = words.CODE_FAILED
    if where.enabled:
        try:
            text = words.emergency_code(str(where.address), str(await common.api(link).resume_code(profile)))
        except RemoteError as e:
            errors.note(e, errors.kind_of(e))
    sent = await tg.persist(bot, place, text, hide_only(), pace=pace.of(bot))
    if not sent.done:
        log.warning("пауза: сообщение об аварийном коде в чат %d не ушло: %s", place.chat, sent.outcome)


async def _pause(link: Link, profile: int, days: int) -> Paused | None:
    """Постановка; поставить нельзя — `None`, прочий отказ — наружу."""
    try:
        done: Paused = await common.api(link).pause(profile, days)
        return done
    except RemoteError as e:
        if errors.why(e) != NO_PAUSE:
            raise
        return None


async def on_ask(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, **_: Any) -> None:
    """«⏸️ Пауза»: выбор дней на месте экрана подписки; нельзя — всплывашка почему."""
    profile = common.own(who)
    try:
        sub, where = await _ready(link, profile)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    if not sub.can_pause:
        said, alert = _why(sub)
        await cb.answer(toast_cap(said), show_alert=alert)
        return
    await state.clear()
    await dialog.opened(state, PAUSE, profile)
    await state.update_data({BY_MAIL: where.enabled})
    balance = int(sub.pause_balance)
    await show.edit(cb, db, words.ask(balance, by_mail=where.enabled), kb.pause_kb(profile, balance))
    await cb.answer()


async def on_pick(cb: CallbackQuery, callback_data: PauseCB, state: FSMContext, who: Who, db: Db, link: Link,
                  clock: Clock, **data: Any) -> None:
    """Пресет: пауза сразу, экран подписки с итогом на месте, затем код."""
    profile = common.own(who)
    ctx: dict[str, Any] = dict(state=state, who=who, link=link, clock=clock)
    bot, place, _ = show.origin(cb)
    try:
        where: ResumeWhere = await link.of(mail_api.Api, "notify.mail").resume_where()
        async with dialog.acting(state, PAUSE, profile) as opened:
            done = await _pause(link, profile, max(1, int(callback_data.days)))
        now: Sub | None = await common.api(link).get(profile) if done is None else None
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await state.clear()
    if now is not None:
        said, alert = _why(now)
        await common.back_to_card(cb, db, said, data, alert=alert, **ctx)
        if now.can_resume:
            await _code(bot, place, link, profile, where, bool(opened.get(BY_MAIL)))
        return
    assert done is not None
    await outcome.done_here(cb, db, (common.CARD, 0), data, toast=words.paused_toast(int(done.reserved_days)),
                         note=words.paused_note(clock, done.until), **ctx)
    await _code(bot, place, link, profile, where, bool(opened.get(BY_MAIL)))


async def on_other(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock,
                   **data: Any) -> None:
    """«✏️ Другое»: приглашение прислать число дней."""
    profile = common.own(who)
    try:
        sub: Sub = await common.api(link).get(profile)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await dialog.alive(state, PAUSE, profile)
    if not sub.can_pause:
        await state.clear()
        said, alert = _why(sub)
        await common.back_to_card(cb, db, said, data, alert=alert, state=state, who=who, link=link, clock=clock)
        return
    await state.set_state(PauseDays.value)
    await show.ask_here(cb, db, state, words.other(int(sub.pause_balance)), common.CARD)
    await cb.answer()


async def on_days(message: Message, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock,
                  **data: Any) -> None:
    """Своё число дней: не число или больше счёта — переспрос; иначе пауза и экран подписки новым сообщением. Два числа
    подряд ставят одну паузу: второе видит диалог уже взятым."""
    profile = common.own(who)
    ctx = dict(data, who=who, link=link, clock=clock)
    await show.keep_input(db, message)
    try:
        sub, where = await _ready(link, profile)
        async with dialog.acting(state, PAUSE, profile) as opened:
            done: Paused | None = None
            if sub.can_pause:
                days = parse_uint(message.text, 1, int(sub.pause_balance))
                if days is None:
                    await dialog.reopen(state, opened, PAUSE, profile)
                    await show.ask_tracked(message, db, words.bad_days(int(sub.pause_balance)))
                    return
                done = await _pause(link, profile, days)
                if done is None:
                    sub = await common.api(link).get(profile)
            note = words.paused_note(clock, done.until) if done is not None else await _why_note(link, sub)
    except RemoteError as e:
        if errors.why(e) != NO_PROFILE:
            raise
        await show.gone(message, db, state, ctx)
        return
    await state.clear()
    await show.back_to_context(message, db, opened, state=state, **ctx, note=note)
    if message.bot is not None and (done is not None or sub.can_resume):
        await _code(message.bot, Place.of(message), link, profile, where, bool(opened.get(BY_MAIL)))


async def on_cancel(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock,
                    **_: Any) -> None:
    """«⬅️ Отмена» выбора дней: экран подписки на месте."""
    try:
        shown = await card.parts(link, clock, common.own(who))
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await state.clear()
    await show.edit(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="client.subscriptions.pause")
    router.callback_query(PauseCB.filter(F.action == "ask"))(on_ask)
    router.callback_query(PauseCB.filter(F.action == "pick"))(on_pick)
    router.callback_query(PauseCB.filter(F.action == "other"))(on_other)
    router.callback_query(PauseCB.filter(F.action == "cancel"))(on_cancel)
    router.message(PauseDays.value)(on_days)
    return router


__all__ = ["make_router"]
