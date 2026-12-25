"""sites.py — экран «📋 Свои сайты» (вид `sites` реестра у трёх ролей) и «убрать» у адреса.

Удаление — сразу, итог всплывашкой (`routing.domain_remove`: перезапись, второй раз — «такого не было», безвредно).
Адрес в данные кнопки не влезает (64 байта): кнопка несёт номер в показанном списке и метку самого адреса; список с
показа сдвинулся (двойное нажатие, правка из другого места) — ничего не удаляем наугад, список заново.
"""
from __future__ import annotations

from html import escape
from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import errors, outcome, paging, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import RoutingCB
from awgbot.bot.handlers.rfaccess import common
from awgbot.bot.keyboards.common import entry_tag
from awgbot.bot.keyboards.rfaccess import sites as kb
from awgbot.bot.keyboards.rfaccess.terms import SITES_SCREEN
from awgbot.bot.middleware import ADMIN, CLIENT, INVITED
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.rfaccess import sites as words
from awgbot.render.textfmt.atoms import Toast, toast


def _page(role: str, profile: int, s: common.Seen, place: Place | None) -> screens.Parts:
    chunk, cur, total = paging.cut(list(enumerate(s.domains)), paging.page_of(place, SITES_SCREEN, profile))
    return (words.page(common.steps(role, profile, s.name), len(s.domains), [(d, kb.remove(profile, i, d)) for i, d in chunk],
                       kb.turns(profile, cur, total), kb.actions(profile, some=bool(s.domains)), (cur, total),
                       admin=role == ADMIN), common.under(role, s.name))


async def parts(link: Link, who: Who, role: str, profile: int, place: Place | None,
                s: common.Seen | None = None) -> screens.Parts | None:
    """(текст, панель) списка; раздел закрыт — `None`; профиля нет — отказ `no_profile` наружу. `s` — уже прочитанное: список
    — хозяин слоя, и второй раз ради него не читается."""
    if s is None:
        s = await common.seen(link, who, role, profile)
    return _page(role, profile, s, place) if common.visible(s.subject) else None


async def _screen(ref: int, *, who: Who, link: Link, role: str, place: Place | None = None,
                  **_: Any) -> screens.Parts | None:
    profile = common.profile_of(who, role, ref)
    if profile is None:
        return None
    try:
        return await parts(link, who, role, profile, place)
    except RemoteError as e:
        if errors.why(e) != NO_PROFILE:
            raise
        return None


for _role in (ADMIN, CLIENT, INVITED):
    screens.register(common.SITES, _screen, role=_role)


async def on_sites(cb: CallbackQuery, callback_data: RoutingCB, state: FSMContext, who: Who, db: Db, link: Link,
                   role: str, **_: Any) -> None:
    """Дверь панели, листание, путь; прежний диалог закрыт."""
    profile = common.profile_of(who, role, callback_data.ref)
    if profile is None:
        await common.closed(cb, role)
        return
    try:
        shown = await parts(link, who, role, profile, show.origin(cb)[1])
    except RemoteError as e:
        await common.refused(cb, e, role)
        return
    if shown is None:
        await common.closed(cb, role)
        return
    await state.clear()
    await show.edit(cb, db, *shown)
    await cb.answer()


async def on_del(cb: CallbackQuery, callback_data: RoutingCB, state: FSMContext, who: Who, db: Db, link: Link, role: str,
                 **data: Any) -> None:
    profile = common.profile_of(who, role, callback_data.ref)
    if profile is None:
        await common.closed(cb, role)
        return
    place = show.origin(cb)[1]
    try:
        s = await common.seen(link, who, role, profile)
        if not common.visible(s.subject):
            await common.closed(cb, role)
            return
        idx = int(callback_data.idx)
        if not (0 <= idx < len(s.domains)) or callback_data.tag != entry_tag(s.domains[idx]):
            await errors.tell(cb, Toast.list_changed)
            await show.edit(cb, db, *_page(role, profile, s, place))
            return
        gone = s.domains[idx]                       # итог начинается с адреса: всплывашка без заглавной
        await common.routing(link).domain_remove(profile, gone)
    except RemoteError as e:
        await common.refused(cb, e, role)
        return
    await state.clear()
    await outcome.done_here(cb, db, (common.SITES, profile), data, toast=toast(words.removed(gone)), who=who,
                            trace=escape(words.removed(gone), quote=False), link=link, role=role)


def make_router() -> Router:
    router = Router(name="rfaccess.sites")
    router.callback_query(RoutingCB.filter(F.action == "sites"))(on_sites)
    router.callback_query(RoutingCB.filter(F.action == "del"))(on_del)
    return router


__all__ = ["make_router", "parts"]
