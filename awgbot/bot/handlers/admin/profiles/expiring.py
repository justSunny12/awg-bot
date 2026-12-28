"""expiring.py — «🟡» списка профилей администратора: чья подписка истекает, когда и «продлить» прямо из строки.
Входы: отбор, счётчик главной (вид `expiring` реестра), листание, возврат после продления отсюда.

Чего бот не решает: кому подписка «истекает» и в каком порядке — `subscription.expiring` (порог по длине периода,
ближайшие первыми). Истекающая — не истёкшая, остаток — в ответе: подписок для него не читаем.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.bot import screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import Menu
from awgbot.bot.keyboards.profiles import roster as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.profiles import roster
from awgbot.bot.store import Db
from awgbot.render.profiles import roster as words
from awgbot.render.textfmt import rich


async def parts(link: Link, place: Place | None, *, gateways: bool,
                empty: bool = True) -> tuple[str, InlineKeyboardMarkup] | None:
    """(текст, панель) списка на запомненной странице чата; никто не истекает и `empty` ложно — `None`
    (продление из списка тогда возвращает в карточку). Профиль, пропавший между чтениями, — без строки. `gateways` — «🛰» в
    панели."""
    r = await roster.read(link)
    people = {int(p.id): p for p in r.people}
    soon = [(people[int(e.profile)], int(e.left_s)) for e in r.expiring if int(e.profile) in people]
    if not soon and not empty:
        return None
    chunk, page = roster.cut(soon, place, kb.EXPIRING)
    table = rich.table((roster.door(r, p), words.ending(left, kb.extend(int(p.id)))) for p, left in chunk)
    return roster.screen(r, kb.EXPIRING, page, table or rich.para(words.NONE_EXPIRING), kb.turns(kb.EXPIRING, *page),
                         kb.add(kb.EXPIRING), gateways=gateways)


async def _screen(ref: int, *, link: Link, place: Place | None = None, gateways: bool = False, **_: Any) -> screens.Parts | None:
    """Вид `expiring`: счётчик главной — с той страницы, на которой человек был."""
    return await parts(link, place, gateways=gateways)


screens.register(kb.EXPIRING, _screen, role=ADMIN)


async def on_menu(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, gateways: bool = False, **_: Any) -> None:
    """Отбор, листание и «Отмена» продления отсюда: диалог сброшен, список на месте."""
    shown = await parts(link, show.origin(cb)[1], gateways=gateways)
    await state.clear()                 # после чтений: отказ не закрывает открытый ввод, экран же не открылся
    if shown is not None:
        await show.edit_nav(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.profiles.expiring")
    router.callback_query(Menu.filter(F.action == kb.EXPIRING))(on_menu)
    return router


__all__ = ["make_router", "parts"]
