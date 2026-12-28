"""resume.py — «снять паузу» профиля администратором: вопрос слоем над карточкой с тумблером «уведомить», снятие, карточка
с итогом всплывашкой.

Запасной выход для человека, который запер себя паузой (Telegram у него — только через этот VPN). Паузы уже нет (сняли
из другого места) — окно и свежая карточка: и до вопроса (по `Sub.pause`), и после — отказом `not_paused` самого снятия.
Вопрос — диалог (`bot/dialog.py`): после закрытия его кнопки — устаревшие, двойное касание снимает один раз, иной отказ
оставляет слой и тумблер живыми.

Чего бот не решает: можно ли снять, сколько дней пауза шла и каким стал конец — ответ агента; кому сказать о снятии —
агент по аргументу `notify`.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import NOT_PAUSED, Resumed
from awgbot.bot import dialog, errors, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.handlers.admin.profiles import common, notify
from awgbot.bot.keyboards.profiles import resume as kb
from awgbot.bot.keyboards.profiles.terms import CARD
from awgbot.bot.middleware import arrows_of, gateways_of
from awgbot.bot.profiles import card
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.profiles import terms
from awgbot.render.profiles import resume as words
from awgbot.render.textfmt.atoms import Toast, toast_cap

LIFT: Final = "resume"                 # вид диалога вопроса


async def on_resume(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    **data: Any) -> None:
    s = await card.pressed(cb, callback_data.client_id, state, db, link, clock, data)
    if s is None:
        return
    await state.clear()
    if s.sub.pause is None:
        await cb.answer(Toast.not_paused, show_alert=True)
        await show.edit(cb, db, *card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
        return
    await notify.reset_notify(state)
    await dialog.opened(state, LIFT, s.id)
    await show.over(cb, db, CARD, s.id, (words.ASK, kb.rows(s.id, notify=True)), data,
                    card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
    await cb.answer()


async def on_toggle(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    **data: Any) -> None:
    n = callback_data.client_id
    s = await card.pressed(cb, n, state, db, link, clock, data)
    if s is None:
        return
    on = await notify.flipped(state, LIFT, n)
    await show.over(cb, db, CARD, n, (words.ASK, kb.rows(n, notify=on)), data, card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
    await cb.answer()


async def on_yes(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                 **data: Any) -> None:
    n = callback_data.client_id
    ctx: dict[str, Any] = dict(state=state, link=link, clock=clock)
    try:
        async with dialog.acting(state, LIFT, n) as opened:
            done: Resumed = await link.of(subscription_api.Api, "subscription").resume(n, notify.of(opened))
    except RemoteError as e:
        if errors.why(e) != NOT_PAUSED:
            await errors.refused(cb, e, common.GONE)
            return
        await state.clear()
        await outcome.done_here(cb, db, (CARD, n), data, fail=Toast.not_paused, **ctx)
        return
    await state.clear()
    said = toast_cap(words.resumed_toast(clock, int(done.days), done.end))
    await outcome.done_here(cb, db, (CARD, n), data, toast=said, mark=terms.SUB, trace=said, **ctx)


def make_router() -> Router:
    router = Router(name="admin.profiles.resume")
    router.callback_query(ClientCB.filter(F.action == "resume_pause"))(on_resume)
    router.callback_query(ClientCB.filter(F.action == kb.TOGGLE))(on_toggle)
    router.callback_query(ClientCB.filter(F.action == "resume_pause_yes"))(on_yes)
    return router


__all__ = ["make_router"]
