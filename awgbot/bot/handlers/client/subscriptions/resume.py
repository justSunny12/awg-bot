"""resume.py — «снять» у приостановки: своя пауза снимается сразу, без вопроса; итог — всплывашкой.

Чью паузу можно снять, решает агент: нет никакой — `not_paused`, стоит пауза администратора — `denied{admin_pause}`;
кнопка тогда из прежнего сообщения, и на её месте — нынешний экран.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.subscription.model import ADMIN_PAUSE, NOT_PAUSED, Resumed
from awgbot.bot import errors, outcome
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import PauseCB
from awgbot.bot.handlers.client.subscriptions import common
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.subscriptions import resume as words
from awgbot.render.subscriptions import terms
from awgbot.render.textfmt.atoms import Toast


def _said(e: RemoteError) -> str | None:
    """Слова отказа снятия; не о паузе — `None`."""
    if errors.why(e) == NOT_PAUSED:
        return Toast.not_paused
    if e.name == "denied" and e.data.get("why") == ADMIN_PAUSE:
        return words.BY_ADMIN
    return None


async def on_resume(cb: CallbackQuery, who: Who, db: Db, link: Link, clock: Clock, **data: Any) -> None:
    ctx: dict[str, Any] = dict(who=who, link=link, clock=clock)
    try:
        done: Resumed = await common.api(link).resume(common.own(who))
    except RemoteError as e:
        said = _said(e)
        if said is None:
            await errors.refused(cb, e, common.GONE)
            return
        await common.back_to_card(cb, db, said, data, **ctx)
        return
    await outcome.done_here(cb, db, (common.CARD, 0), data, toast=words.resumed(int(done.days)), mark=terms.STATE,
                            trace=words.resumed(int(done.days)), **ctx)


def make_router() -> Router:
    router = Router(name="client.subscriptions.resume")
    router.callback_query(PauseCB.filter(F.action == "resume"))(on_resume)
    return router


__all__ = ["make_router"]
