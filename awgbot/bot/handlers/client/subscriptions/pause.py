"""pause.py — «взять паузу» пользователя, слоями над экраном подписки: сколько дней (пресет ставит паузу сразу,
«✏️ Другое» — ввод), постановка и аварийный код отдельным сообщением. Итог пресета — всплывашкой, ввода — новым
состоянием на экране подписки.

Выбор дней — диалог (`bot/dialog.py`): двойной тап ставит паузу один раз, кнопки прежнего экрана отвечают как
устаревшие. Можно ли поставить, решает агент (`Sub.can_pause`, отказ `no_pause`); почему нельзя — по самой подписке,
прочитанной после отказа: срок вышел, дней нет или пауза уже идёт. Больше счёта агент не даёт — берёт, сколько есть.

Код выпускает второе действие — после паузы, если выйти из неё письмом можно (`resume_where`, прочитан до паузы).
Слой выбора в этом случае не предупреждал, что бот станет недоступен, поэтому несостоявшийся код молчанием не
кончается: пауза стоит, и человеку говорится, что письмом её не снять. Так же — когда ответ о паузе потерялся (агент
её записал, а человек увидел «нет ответа» и повторил): своя пауза уже идёт — вместе с отказом выпускается и код; и
когда выход письмом выключили, пока человек выбирал дни: что ему обещал слой, помнит диалог (`BY_MAIL`). Сообщение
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
from awgbot.render.subscriptions import terms
from awgbot.render.textfmt.atoms import Toast, toast_cap

log = logging.getLogger(__name__)

PAUSE: Final = "pause"                 # вид диалога выбора дней
BY_MAIL: Final = "by_mail"             # слой выбора обещал выход письмом: предупреждения о Telegram не было


async def _ready(link: Link, profile: int) -> tuple[Sub, ResumeWhere]:
    """Подписка и выход письмом — одной пачкой."""
    got = reads.batch_ok(await link.batch(common.api(link).get.call(profile),
                                          link.of(mail_api.Api, "notify.mail").resume_where.call()), NO_PROFILE)
    return got[0], got[1]


def _spent(sub: Sub) -> bool:
    """Паузы нет, срок есть, а дней на счету нет."""
    return sub.pause is None and sub.end_shown is not None and sub.pause_balance <= 0


def _why(sub: Sub) -> str:
    """Почему поставить нельзя — нажатию. Прочее — кнопка прежнего сообщения: пауза уже идёт, подписка бессрочная."""
    if sub.status == "expired":
        return words.EXPIRED
    if _spent(sub):
        return words.NO_DAYS_YEAR if sub.kind == "year" else words.NO_DAYS
    return Toast.stale


async def _why_typed(link: Link, sub: Sub) -> str:
    """Почему поставить нельзя — вводу, слоем на экране подписки: места больше, чем во всплывашке."""
    if sub.status == "expired":
        return words.EXPIRED
    if _spent(sub):
        rules: Rules = await common.api(link).rules()
        return words.no_days(int(rules.pause_month_days), int(rules.pause_total_days))
    return words.UNAVAILABLE


async def _code(bot: Bot, place: Place, link: Link, profile: int, where: ResumeWhere, promised: bool) -> None:
    """Аварийный код — отдельным сообщением: его надо сохранить. Выхода письмом нет, а слой выбора его обещал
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


async def on_ask(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock,
                 **data: Any) -> None:
    """«взять паузу»: выбор дней слоем над экраном подписки; нельзя — окном почему."""
    profile = common.own(who)
    try:
        s = await common.seen(link, profile, link.of(mail_api.Api, "notify.mail").resume_where.call())
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    where: ResumeWhere = s.more[0]
    if not s.sub.can_pause:
        await cb.answer(toast_cap(_why(s.sub)), show_alert=True)
        return
    await state.clear()
    await dialog.opened(state, PAUSE, profile)
    await state.update_data({BY_MAIL: where.enabled})
    balance = int(s.sub.pause_balance)
    await show.over(cb, db, common.CARD, 0, (words.ask(balance, by_mail=where.enabled),
                                             kb.days_rows(profile, balance, common.CANCEL)), data,
                    host=await card.parts(link, clock, profile, s))
    await cb.answer()


async def on_pick(cb: CallbackQuery, callback_data: PauseCB, state: FSMContext, who: Who, db: Db, link: Link,
                  clock: Clock, **data: Any) -> None:
    """Пресет: пауза сразу, экран подписки на месте и всплывашка, затем код."""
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
        await common.back_to_card(cb, db, _why(now), data, **ctx)
        if now.can_resume:
            await _code(bot, place, link, profile, where, bool(opened.get(BY_MAIL)))
        return
    assert done is not None
    said = words.paused(int(done.reserved_days))
    try:
        await outcome.done_here(cb, db, (common.CARD, 0), data, toast=said, mark=terms.STATE, trace=said, **ctx)
    finally:                                               # пауза уже идёт: сбой показа не оставляет её без кода выхода
        await _code(bot, place, link, profile, where, bool(opened.get(BY_MAIL)))


async def on_other(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock,
                   **data: Any) -> None:
    """«✏️ Другое»: ввод числа дней слоем."""
    profile = common.own(who)
    try:
        s = await common.seen(link, profile)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await dialog.alive(state, PAUSE, profile)
    if not s.sub.can_pause:
        await state.clear()
        await common.back_to_card(cb, db, _why(s.sub), data, state=state, who=who, link=link, clock=clock)
        return
    await state.set_state(PauseDays.value)
    await show.ask_over(cb, db, state, words.number(int(s.sub.pause_balance)), common.CARD, 0, data,
                        await card.parts(link, clock, profile, s))
    await cb.answer()


async def on_days(message: Message, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock,
                  **data: Any) -> None:
    """Своё число дней: не число или больше счёта — тот же ввод с причиной; иначе пауза и экран подписки. Два числа
    подряд ставят одну паузу: второе видит диалог уже взятым."""
    profile = common.own(who)
    ctx: dict[str, Any] = dict(data, who=who, link=link, clock=clock)
    await show.keep_input(db, message)
    try:
        sub, where = await _ready(link, profile)
        async with dialog.acting(state, PAUSE, profile) as opened:
            done: Paused | None = None
            if sub.can_pause:
                most = int(sub.pause_balance)
                days = parse_uint(message.text, 1, most)
                if days is None:
                    await dialog.reopen(state, opened, PAUSE, profile)
                    await show.back_to_context(message, db, opened, fail=words.bad_days(most), again=words.number(most),
                                               state=state, **ctx)
                    return
                done = await _pause(link, profile, days)
                if done is None:
                    sub = await common.api(link).get(profile)
            why = "" if done is not None else await _why_typed(link, sub)
    except RemoteError as e:
        if errors.why(e) != NO_PROFILE:
            raise
        await show.gone(message, db, state, ctx)
        return
    await state.clear()
    try:
        await show.back_to_context(message, db, opened, mark="" if why else terms.STATE, fail=why, state=state, **ctx)
    finally:                                               # как у кнопки: сбой показа не оставляет паузу без кода выхода
        if message.bot is not None and (done is not None or sub.can_resume):
            await _code(message.bot, Place.of(message), link, profile, where, bool(opened.get(BY_MAIL)))


def make_router() -> Router:
    router = Router(name="client.subscriptions.pause")
    router.callback_query(PauseCB.filter(F.action == "ask"))(on_ask)
    router.callback_query(PauseCB.filter(F.action == "pick"))(on_pick)
    router.callback_query(PauseCB.filter(F.action == "other"))(on_other)
    router.message(PauseDays.value)(on_days)
    return router


__all__ = ["make_router"]
