"""card.py — карточка профиля у администратора (вид `cl` реестра экранов): дверь в списках, ссылка `/start cl-<n>`, возврат
после слоёв правки. Чтения и склейка — `bot/profiles/card`. Профиля или карточки у него нет — нажатию всплывашка или
главная, ссылке — главная.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import errors, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.handlers import home
from awgbot.bot.keyboards.profiles.terms import CARD
from awgbot.bot.middleware import ADMIN, arrows_of, gateways_of
from awgbot.bot.profiles import card
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock


OPEN: Final = frozenset({"open", "gen_for"})        # второе — «Выдать конфиг» прежнего сообщения


async def _screen(ref: int, **ctx: Any) -> screens.Parts | None:
    """Вид `cl`; профиля или карточки у него нет — экраном вида служит главная: ссылка правит живое меню на месте, с
    меткой «-n» — новое внизу, как у любого экрана."""
    try:
        s = await card.seen(ctx["link"], ref)
    except RemoteError as e:
        if errors.why(e) != NO_PROFILE:
            raise
        s = None
    return await home.render_main(**ctx) if s is None else card.parts(ctx["clock"], s, arrows=arrows_of(ctx), gateways=gateways_of(ctx))


screens.register(CARD, _screen, role=ADMIN)


async def on_open(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  **data: Any) -> None:
    """Имя в списке, шаг пути, «👤 В карточку» под приглашением: карточка на месте нажатого, прежний диалог закрыт."""
    s = await card.pressed(cb, callback_data.client_id, state, db, link, clock, data)
    if s is None:
        return
    await state.clear()
    await show.edit_nav(cb, db, *card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.profiles.card")
    router.callback_query(ClientCB.filter(F.action.in_(OPEN)))(on_open)
    return router


__all__ = ["make_router", "on_open"]
