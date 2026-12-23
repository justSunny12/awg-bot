"""grace.py — «⏱ Отсрочка +N дн.» уведомления о скором конце подписки: взять отсрочку, итог — на месте уведомления.

Кнопка живёт под старым сообщением: отсрочку могли взять, а подписку — продлить или сменить. Положена ли она сейчас,
решает агент (`no_offer`); кнопка чужого профиля (уведомление переслано или профиль сменился) — тот же ответ.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.subscription.model import NO_OFFER, GraceTaken
from awgbot.bot import errors, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GraceCB
from awgbot.bot.handlers.client.subscriptions import common
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.subscriptions import grace as words
from awgbot.render.textfmt.atoms import toast_cap


async def on_take(cb: CallbackQuery, callback_data: GraceCB, who: Who, db: Db, link: Link, clock: Clock,
                  **_: Any) -> None:
    profile = common.own(who)
    if callback_data.ref != profile:
        await cb.answer(toast_cap(words.STALE), show_alert=True)
        return
    try:
        done: GraceTaken = await common.api(link).grace_take(profile)
    except RemoteError as e:
        await errors.refused(cb, e, {**common.GONE, NO_OFFER: words.STALE})
        if errors.why(e) == NO_OFFER:
            bot, place, mid = show.origin(cb)
            await show.dim(bot, place.chat, mid)
        return
    await show.edit(cb, db, words.taken(clock, done.until, int(done.days)), None)
    await cb.answer(words.taken_toast(int(done.days)))


def make_router() -> Router:
    router = Router(name="client.subscriptions.grace")
    router.callback_query(GraceCB.filter(F.action == "take"))(on_take)
    return router


__all__ = ["make_router"]
