"""common.py — помощники раздела подписки: договор агента, свой профиль, таблица «профиля нет», отказ с возвратом на
экран подписки."""
from __future__ import annotations

from typing import Any, Final

from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import screens, show
from awgbot.bot.agent import Link
from awgbot.bot.store import Db
from awgbot.render.textfmt.atoms import Toast, toast_cap

CARD: Final = "sub"                                # вид экрана подписки в реестре
GONE: Final = {NO_PROFILE: Toast.no_profile}       # профиля нет — нажатию всплывашка


def api(link: Link) -> Any:
    return link.of(subscription_api.Api, "subscription")


def own(who: Who) -> int:
    """Свой профиль: слово маршрута `client` — только у участника с ним."""
    assert who.profile is not None
    return int(who.profile)


async def back_to_card(cb: CallbackQuery, db: Db, said: str, data: dict[str, Any], *, alert: bool = True,
                       **ctx: Any) -> None:
    """Действие не вышло, экран под кнопкой устарел: всплывашка и экран подписки на его месте; не собрался —
    остаётся одна всплывашка."""
    await cb.answer(toast_cap(said), show_alert=alert)
    shown = await screens.render(CARD, 0, data, chat_id=show.origin(cb)[1], db=db, **ctx)
    if shown is not None:
        await show.edit(cb, db, *shown)


__all__ = ["CARD", "GONE", "api", "back_to_card", "own"]
