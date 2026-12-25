"""add.py — «➕ Сайт»: приглашение на месте экрана и приём пачки адресов; итог — первыми строками экрана, откуда
начат ввод (панель или список), новым сообщением.

Адреса — как ввёл человек: разбирает и отвергает агент (`routing.domains_add`), бот только делит сообщение на
записи.
Добавление — под диалогом ввода: два сообщения подряд добавляют один раз, второе видит ввод уже взятым. Разрешение
могли отозвать во время ввода — проверка та же, что на кнопках; тогда итог — на главной. Исход неизвестен (`errors.unsure`) —
ввод закрыт: повтор того же сообщения добавил бы второй раз то, что, может быть, уже добавлено.
"""
from __future__ import annotations

import re
from typing import Any, Final, get_args

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import Who
from awgbot.agent.routing.model import NOT_ALLOWED, DomainsAdded, DomainWhy, Entries
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import dialog, errors, links, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import RoutingCB
from awgbot.bot.handlers import pick
from awgbot.bot.handlers.rfaccess import common
from awgbot.bot.lists import snapshot
from awgbot.bot.place import Place
from awgbot.bot.states import RoutingDomains
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Max
from awgbot.render.clock import Clock
from awgbot.render.rfaccess import add as words
from awgbot.render.rfaccess.terms import UNAVAILABLE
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
                 role: str, **_: Any) -> None:
    """Приглашение; «✖️ Отмена» и итог — туда, откуда пришли: панель (`tag="panel"`) или список."""
    profile = common.profile_of(who, role, callback_data.ref)
    if profile is None:
        await common.closed(cb, role)
        return
    try:
        subject, _domains = await common.subject_and_domains(link, profile)
    except RemoteError as e:
        await common.refused(cb, e, role)
        return
    if not common.visible(subject):
        await common.closed(cb, role)
        return
    await state.set_state(RoutingDomains.value)
    await dialog.opened(state, ADD, profile)
    origin = common.PANEL if callback_data.tag == "panel" else common.SITES
    await show.ask_here(cb, db, state, words.PROMPT, origin, profile, **{PROFILE: profile})
    await cb.answer()


async def _snap(db: Db, port: Any, clock: Clock, place: Place, profile: int, o: words.Outcome,
                refused: list[tuple[str, DomainWhy]]) -> str:
    """Параметр снимка всех отказов, если какой-то причины больше показанных; «⬅️ Назад» снимка — список сайтов."""
    if not o.needs_snap:
        return ""
    return await db.run(snapshot.keep, links.bot_name(port), place.chat, words.SNAP_TITLE, words.snap_rows(refused),
                        RoutingCB(action="sites", ref=profile).pack(), now=clock.now, tz=clock.tz)


async def on_input(message: Message, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock, role: str,
                   **data: Any) -> None:
    ctx = dict(data, who=who, link=link, clock=clock, role=role)
    await show.keep_input(db, message)
    before = await state.get_data()
    profile = int(before.get(PROFILE) or 0)
    took, over = entries(message.text or "")
    try:
        subject, _domains = await common.subject_and_domains(link, profile)
    except RemoteError as e:
        if errors.why(e) != NO_PROFILE:
            raise                                          # не исполнено ничего: ввод жив, слова говорит вход
        await show.gone(message, db, state, ctx)
        return
    try:
        async with dialog.acting(state, ADD, profile) as opened:
            if not common.visible(subject):
                done = None
            elif took:
                done = await common.routing(link).domains_add(profile, took)
            else:
                done = DomainsAdded(added=[], refused=[], over_limit=0, limit=0, routed_now=0, routed_later=0)
    except RemoteError as e:
        if errors.why(e) == NO_PROFILE:
            await show.gone(message, db, state, ctx)
            return
        unsure = errors.unsure(e)
        if unsure is not None:
            errors.note(e, unsure)
            # добавление могло пройти: ввод заново не открывается — экран, откуда начат ввод, прочитанный заново
            await pick.clear_keep(state)
            await show.back_to_context(message, db, before, note=errors.line(unsure), state=state, **ctx)
            return
        if errors.why(e) != NOT_ALLOWED:
            raise
        done = None
    await pick.clear_keep(state)
    if done is None:
        await show.back_to_context(message, db, {}, fail=UNAVAILABLE, note=fail(UNAVAILABLE), state=state, **ctx)
        return
    refused: list[tuple[str, DomainWhy]] = [(str(r.entry), r.why) for r in done.refused]
    o = words.Outcome(added=[str(d) for d in done.added], refused=refused,
                      over_limit=int(done.over_limit) + over, limit=int(done.limit), routed_now=int(done.routed_now),
                      owner=common.foreign(who, role, profile))
    snap = await _snap(db, data.get("port"), clock, Place.of(message), profile, o, refused)
    note = words.report(o, bot_username=links.bot_name(data.get("port")) if snap else "", snap=snap)
    await show.back_to_context(message, db, opened, note=note, state=state, **ctx)


def make_router() -> Router:
    router = Router(name="rfaccess.add")
    router.callback_query(RoutingCB.filter(F.action == "add"))(on_add)
    router.message(RoutingDomains.value)(on_input)
    return router


__all__ = ["ENTRIES_MAX", "entries", "make_router"]
