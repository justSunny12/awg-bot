"""add.py — «➕ Сайт»: ввод слоем над экраном, откуда пришли (панель или список), и приём пачки адресов.

Адреса — как ввёл человек: разбирает и отвергает агент (`routing.domains_add`), бот только делит сообщение на
записи.
Добавление — под диалогом ввода: два сообщения подряд добавляют один раз, второе видит ввод уже взятым. Разрешение
могли отозвать во время ввода — проверка та же, что на кнопках; тогда отказ — на главной. Исход неизвестен (`errors.unsure`) —
ввод закрыт: повтор того же сообщения добавил бы второй раз то, что, может быть, уже добавлено.
"""
from __future__ import annotations

import re
from typing import Any, Final, get_args

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import Who
from awgbot.agent.routing.model import NOT_ALLOWED, DomainsAdded, DomainWhy, Entries, Subject
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import dialog, errors, links, paging, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import RoutingCB
from awgbot.bot.handlers.rfaccess import common, panel, sites
from awgbot.bot.keyboards.rfaccess.terms import FROM_PANEL, SITES_SCREEN
from awgbot.bot.lists import snapshot
from awgbot.bot.place import Place
from awgbot.bot.states import RoutingDomains
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Max
from awgbot.render.clock import Clock
from awgbot.render.rfaccess import add as words
from awgbot.render.rfaccess.terms import SITES, UNAVAILABLE, site
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import fail

ADD: Final = "rf_add"                     # вид диалога ввода
PROFILE: Final = "rt_profile"             # чей список пополняется — у администратора это не он сам
ENTRIES_MAX: Final[int] = next(a.n for a in get_args(Entries) if isinstance(a, Max))   # предел пачки договора


def entries(text: str) -> tuple[list[str], int]:
    """(записи агенту, сколько не ушло сверх предела пачки). Делит, как агент, — пробелами, строками, запятыми, точками с
    запятой: предел пачки — в записях."""
    took = [x for x in re.split(r"[\s,;]+", text) if x]
    return took[:ENTRIES_MAX], max(0, len(took) - ENTRIES_MAX)


async def on_add(cb: CallbackQuery, callback_data: RoutingCB, state: FSMContext, who: Who, db: Db, link: Link,
                 role: str, **data: Any) -> None:
    """Ввод слоем над экраном, откуда пришли: панель (`tag`) или список; «Отмена» и итог — он же."""
    profile = common.profile_of(who, role, callback_data.ref)
    if profile is None:
        await common.closed(cb, role)
        return
    from_panel = callback_data.tag == FROM_PANEL
    place = show.origin(cb)[1]
    try:
        host = await (panel if from_panel else sites).parts(link, who, role, profile, place)
    except RemoteError as e:
        await common.refused(cb, e, role)
        return
    if host is None:
        await common.closed(cb, role)
        return
    await state.clear()
    await state.set_state(RoutingDomains.value)
    await dialog.opened(state, ADD, profile)
    await show.ask_over(cb, db, state, words.PROMPT, common.PANEL if from_panel else common.SITES, profile, data, host,
                        **{PROFILE: profile})
    await cb.answer()


async def _more(db: Db, port: Any, clock: Clock, place: Place, profile: int, refused: list[tuple[str, DomainWhy]]) -> str:
    """Дверь в снимок всех отказов, когда поимённо они не помещаются; снимок не записался — пусто. «⬅️ Назад» снимка —
    список сайтов."""
    if len(refused) <= words.SHOWN:
        return ""
    key = await db.run(snapshot.keep, links.bot_name(port), place.chat, words.SNAP_TITLE, words.snap_rows(refused),
                       RoutingCB(action="sites", ref=profile).pack(), now=clock.now, tz=clock.tz)
    return rich.go(key, words.rest(len(refused))) if key else ""


async def on_input(message: Message, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock, role: str,
                   **data: Any) -> None:
    """Пачка адресов: принятое — на экране сразу, подсвечено; не принятое — в том же слое, и ввод жив — человек дошлёт
    исправленное. Принято всё — слоя нет."""
    ctx = dict(data, who=who, link=link, clock=clock, role=role)
    place = Place.of(message)
    await show.keep_input(db, message)
    memo = await state.get_data()
    profile = int(memo.get(PROFILE) or 0)
    took, over = entries(message.text or "")

    async def again(why: str, blocks: tuple[str, ...] = (), mark: tuple[str, ...] = ()) -> None:
        await show.back_to_context(message, db, memo, fail=why, again=(*blocks, *words.PROMPT), mark=mark, state=state, **ctx)
    if not took:
        await again(words.NOTHING)
        return
    done: DomainsAdded | None = None
    try:
        async with dialog.acting(state, ADD, profile) as opened:
            subject: Subject = await common.routing(link).subject(profile)
            if common.visible(subject):
                done = await common.routing(link).domains_add(profile, took)
    except RemoteError as e:
        if errors.why(e) == NO_PROFILE:
            await show.gone(message, db, state, ctx)
            return
        unsure = errors.unsure(e)
        if unsure is not None:
            errors.note(e, unsure)
            # добавление могло пройти: ввод заново не открывается — экран, откуда начат ввод, прочитанный заново
            await show.back_to_context(message, db, memo, fail=errors.said(unsure), state=state, **ctx)
            return
        if errors.why(e) != NOT_ALLOWED:
            raise                                          # не исполнено ничего: ввод жив, слова говорит вход
    if done is None:
        await state.clear()
        await show.back_to_context(message, db, {}, fail=UNAVAILABLE, note=fail(UNAVAILABLE), state=state, **ctx)
        return
    if done.added and memo.get("ctx_kind") == common.SITES:   # новые — в конце списка
        paging.remember(place, SITES_SCREEN, profile, paging.LAST)
    mark = (SITES, *(site(str(d)) for d in done.added)) if done.added else ()
    refused: list[tuple[str, DomainWhy]] = [(str(r.entry), r.why) for r in done.refused]
    why, blocks = words.refused(refused, int(done.over_limit) + over, int(done.limit),
                                await _more(db, data.get("port"), clock, place, profile, refused))
    if why:
        await dialog.reopen(state, opened, ADD, profile)
        await again(why, blocks, mark)
        return
    await state.clear()
    await show.back_to_context(message, db, memo, mark=mark, state=state, **ctx)


def make_router() -> Router:
    router = Router(name="rfaccess.add")
    router.callback_query(RoutingCB.filter(F.action == "add"))(on_add)
    router.message(RoutingDomains.value)(on_input)
    return router


__all__ = ["ENTRIES_MAX", "entries", "make_router"]
