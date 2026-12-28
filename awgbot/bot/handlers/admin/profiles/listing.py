"""listing.py — «👥 Профили» администратора: таблица «профиль | места | срок подписки» с отбором, «➕ Профиль».

Показаны владельцы без администратора (его устройства и доступ — на главной). Истекла ли подписка — `Sub.status`
(агент называет истёкшей и подписку, конец которой прошёл до такта сроков); конец — настоящий (`Sub.end_shown`): у
открытой приостановки записанного нет, а бессрочной она от этого не стала.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Sub
from awgbot.bot import screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import Menu
from awgbot.bot.keyboards.bar import bar, steps
from awgbot.bot.keyboards.profiles import roster as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.profiles import roster
from awgbot.bot.store import Db
from awgbot.render.profiles import roster as words
from awgbot.render.textfmt import rich


async def parts(link: Link, place: Place | None, *, gateways: bool) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, панель) списка профилей на запомненной странице чата; `gateways` — «🛰» в панели."""
    r = await roster.read(link, link.of(subscription_api.Api, "subscription").list.call())
    owners = r.owners
    if not owners:                       # отбирать не из чего
        under = bar(ADMIN, "profiles", gateways=gateways, at_root=True)
        assert under is not None
        return rich.path(*steps(ADMIN, "profiles")) + rich.para(words.EMPTY) + kb.add(kb.ALL, first=True), under
    subs: dict[int, Sub] = {int(s.profile): s for s in r.more[0]}
    soon = {int(e.profile) for e in r.expiring}
    chunk, page = roster.cut(owners, place, kb.ALL)
    rows = []
    for p in chunk:
        sub = subs.get(int(p.id))        # заведён между чтениями — срок ещё не прочитан
        expired = sub is not None and sub.status == "expired"
        term = "" if sub is None else words.term(expired=expired, forever=sub.end_shown is None, left_s=int(sub.left_s),
                                                 soon=int(p.id) in soon)
        rows.append((roster.door(r, p, expired=expired), roster.seats(r, p), term))
    return roster.screen(r, kb.ALL, page, rich.table(rows), kb.turns(kb.ALL, *page), kb.add(kb.ALL), gateways=gateways)


async def _screen(ref: int, *, link: Link, place: Place | None = None, gateways: bool = False, **_: Any) -> screens.Parts | None:
    """Вид `clients`: «Отмена» мастера нового профиля — на той странице, с которой его начали."""
    return await parts(link, place, gateways=gateways)


screens.register(kb.ALL, _screen, role=ADMIN)


async def on_list(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, gateways: bool = False, **_: Any) -> None:
    """Панель, «Все профили» главной, отбор, листание: список на месте сообщения, прежний диалог закрыт."""
    shown = await parts(link, show.origin(cb)[1], gateways=gateways)
    await state.clear()                  # после чтений: отказ не закрывает открытый ввод, экран же не открылся
    await show.edit(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.profiles.listing")
    router.callback_query(Menu.filter(F.action == kb.ALL))(on_list)
    return router


__all__ = ["make_router", "on_list", "parts"]
