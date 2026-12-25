"""clear.py — «🗑 Очистить» своих сайтов: вопрос слоем над списком (диалог над профилем) и «🗑 Удалить все».

Очистка — только из открытого вопроса: «🗑 Удалить все» прежнего сообщения (после перезапуска, другого экрана) —
устаревшая кнопка, а не очистка без вопроса. Двойной тап очищает один раз: второе нажатие видит вопрос уже взятым.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.bot import dialog, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import CancelCB, RoutingCB
from awgbot.bot.handlers.rfaccess import common, sites
from awgbot.bot.keyboards.rfaccess import clear as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.rfaccess import clear as words
from awgbot.render.textfmt.atoms import toast_cap

CLEAR: Final = "rf_clear"                 # вид диалога вопроса об очистке


async def on_ask(cb: CallbackQuery, callback_data: RoutingCB, state: FSMContext, who: Who, db: Db, link: Link,
                 role: str, **data: Any) -> None:
    profile = common.profile_of(who, role, callback_data.ref)
    if profile is None:
        await common.closed(cb, role)
        return
    try:
        s = await common.seen(link, who, role, profile)
        host = await sites.parts(link, who, role, profile, show.origin(cb)[1], s)
    except RemoteError as e:
        await common.refused(cb, e, role)
        return
    if host is None:
        await common.closed(cb, role)
        return
    await state.clear()
    await dialog.opened(state, CLEAR, profile)
    await show.over(cb, db, common.SITES, profile, (words.ask(len(s.domains)), kb.answers(
        profile, CancelCB(kind=common.SITES, ref=profile))), data, host=host)
    await cb.answer()


async def on_yes(cb: CallbackQuery, callback_data: RoutingCB, state: FSMContext, who: Who, db: Db, link: Link,
                 role: str, **data: Any) -> None:
    profile = common.profile_of(who, role, callback_data.ref)
    if profile is None:
        await common.closed(cb, role)
        return
    try:
        s = await common.seen(link, who, role, profile)
        if not common.visible(s.subject):
            await common.closed(cb, role)
            return
        async with dialog.acting(state, CLEAR, profile):
            n = int(await common.routing(link).domains_clear(profile))
    except RemoteError as e:
        await common.refused(cb, e, role)
        return
    await state.clear()
    await outcome.done_here(cb, db, (common.SITES, profile), data, toast=toast_cap(words.cleared(n)), trace=words.cleared(n),
                            state=state, who=who, link=link, role=role)


def make_router() -> Router:
    router = Router(name="rfaccess.clear")
    router.callback_query(RoutingCB.filter(F.action == "clear"))(on_ask)
    router.callback_query(RoutingCB.filter(F.action == "clear_yes"))(on_yes)
    return router


__all__ = ["make_router"]
