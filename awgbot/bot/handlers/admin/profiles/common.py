"""common.py — помощники раздела профилей: профиль по номеру, таблица «профиля нет», ручные причины блокировки, ввод слоем
над карточкой.

Таблица «профиля нет» одна на раздел (`GONE`, она же у карточки): таблица модуля — только она и свои коды поверх, иначе
один и тот же пропавший профиль на одном экране говорит одно, на соседнем — другое. Профиль с карточкой под слой —
`bot/profiles/card.pressed`.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import errors, show
from awgbot.bot.agent import Link
from awgbot.bot.profiles.card import GONE, MANUAL
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError

NAME: Final = "name"                    # имя профиля в данных диалога — итогу


async def asked(state: FSMContext) -> int:
    """Профиль открытого ввода — хозяин слоя. Читается до первого ожидания обработчика: второе сообщение, пришедшее вместе
    с первым, иначе нашло бы данные уже стёртыми."""
    return int((await state.get_data()).get("ctx_ref") or 0)


async def lost(message: Message, db: Db, state: FSMContext, e: RemoteError, ctx: dict[str, Any]) -> None:
    """Отказ записи после ввода: профиля не стало — ввод закрыт, причина на главной; иной — наружу, ввод жив."""
    if errors.why(e) != NO_PROFILE:
        raise e
    await state.clear()
    await show.back_to_context(message, db, {}, fail=GONE[NO_PROFILE], state=state, **ctx)


async def profile(link: Link, n: int) -> Profile:
    """Профиль по номеру; нет его — отказ `no_profile` наружу."""
    got: Profile = await link.of(users_api.Api, "users").get(n)
    return got


__all__ = ["GONE", "MANUAL", "NAME", "asked", "lost", "profile"]
