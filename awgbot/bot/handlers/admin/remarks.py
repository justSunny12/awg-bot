"""remarks.py — «🔕 Больше не показывать» под замечаниями при запуске.

Заглушает тот, кто сказал: сервер или шлюз, чьё это сообщение. Заглушаются ровно замечания этого сообщения; агент с тех пор
сказал другие — так и сказано, ничего не меняется. Нажатая кнопка уходит, текст и «Скрыть» остаются: замечания ещё в силе.
"""
from __future__ import annotations

from typing import Any

from aiogram import Router
from aiogram.types import CallbackQuery

from awgbot.agent.health import api as health_api
from awgbot.bot import show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import RemarksCB
from awgbot.bot.filters import RoleFilter
from awgbot.bot.keyboards.common import kept
from awgbot.bot.middleware import ADMIN
from awgbot.render import notice


async def on_mute(cb: CallbackQuery, callback_data: RemarksCB, link: Link, **_: Any) -> None:
    done = await link.of(health_api.Api, "health", to=callback_data.slot or None).remarks_mute(callback_data.mark)
    bot, place, mid = show.origin(cb)
    await show.dim(bot, place.chat, mid, kept(getattr(cb.message, "reply_markup", None), lambda b: b.callback_data != cb.data))
    await cb.answer(notice.REMARKS_MUTED if done else notice.REMARKS_CHANGED)


def make_router() -> Router:
    router = Router(name="admin.remarks")
    router.callback_query.filter(RoleFilter(ADMIN))
    router.callback_query(RemarksCB.filter())(on_mute)
    return router


__all__ = ["make_router"]
