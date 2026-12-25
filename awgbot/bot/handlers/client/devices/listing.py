"""listing.py — «📱 Устройства» пользователя и гостя (вид `devices` реестра): дверь главной, панель, листание, путь
карточки, экран после удаления. Страница — `paging`.

Одна таблица: у пользователя — свои устройства со связью, следом свои переданные другу («передано: …»), следом
переданные ему другом («от профиля …»); у гостя — переданные ему со связью (владелец — строкой над таблицей; их
несколько — справа вместо связи). Значок — по причинам закрытия, видимым смотрящему (`Closure.reasons`): тихой
блокировки администратора он не видит, и значка она не даёт. Чего бот не решает: можно ли добавить ещё — `Seat.free`
(без места «➕ Устройство» нет), на связи ли устройство и чем закрыто — ответы агента.

Пользователю места, первая страница своих, переданные, расход, причины и переданное ему — одной пачкой; причины и
расход переданного ему — второй (по устройству, `read.held_state`).
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Held, Lent, Seat
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import errors, paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import FriendCB, Menu
from awgbot.bot.devices import table
from awgbot.bot.handlers.client.devices import common
from awgbot.bot.keyboards import device_row
from awgbot.bot.keyboards.devices import listing as kb
from awgbot.bot.middleware import CLIENT, INVITED
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.devices import listing as words
from awgbot.render.person import Person


def _owner(held: list[Held]) -> Person | None:
    """Владелец переданного, если он один (по профилю: одинаковые имена — ещё не один человек)."""
    return reads.person(held[0].owner) if len({int(h.owner.profile) for h in held}) == 1 else None


def _page(lines: list[table.Line], place: Place | None, *, guest: bool) -> tuple[list[tuple[str, str]], str, tuple[int, int]]:
    """Строки страницы с дверями, ряд листания и (номер, всего страниц)."""
    chunk, cur, total = paging.cut(lines, paging.page_of(place, kb.SCREEN))
    return [(kb.door(r.label, r.device, guest=guest), right) for r, right in chunk], kb.turns(cur, total, guest=guest), (cur, total)


async def _mine(link: Link, clock: Clock, who: Who, place: Place | None, keep_empty: bool) -> screens.Parts | None:
    profile = int(who.profile or 0)
    devices = link.of(devices_api.Api, "devices")
    calls = [devices.seats.call(profile), devices.list.call(profile, 0, reads.PAGE), devices.lent.call(profile),
             link.of(traffic_api.Api, "traffic").of_devices.call(profile),
             link.of(blocks_api.Api, "blocks").devices.call(profile)]
    if who.holder is not None:
        calls.append(devices.held.call(int(who.holder)))
    got = reads.batch_ok(await link.batch(*calls), NO_PROFILE)
    seat: Seat = got[0]
    listed = await reads.devices_all(link, profile, got[1])
    lent: list[Lent] = got[2]
    held: list[Held] = got[5] if who.holder is not None else []
    if not keep_empty and not listed and not held:
        return None
    holders = {int(x.device.id): device_row.holder(x) for x in lent}
    seen = table.seen(clock, got[3])
    lines = table.lines([d for d in listed if d.holder is None], got[3], got[4], seen)
    # держатель вернул устройство между чтениями — справа связь
    lines += table.lines([d for d in listed if d.holder is not None], got[3], got[4],
                         lambda n: words.lent(holders[n]) if n in holders else seen(n))
    if held:
        lines += await table.held(link, clock, int(who.holder or 0), held, whose=True)
    rows, turns, page = _page(lines, place, guest=False)
    used, limit = int(seat.used), int(seat.limit)
    text = words.mine(common.steps(who, "devices"), rows, turns, used=used, limit=limit, full=bool(limit) and not seat.free,
                      page=page, add=kb.add(first=not lines) if seat.free else "")
    return text, common.under(who, at_root=True)


async def _guest(link: Link, clock: Clock, who: Who, place: Place | None, keep_empty: bool) -> screens.Parts | None:
    holder = int(who.holder or 0)
    held: list[Held] = await link.of(devices_api.Api, "devices").held(holder)
    if not held and not keep_empty:
        return None
    owner = _owner(held) if held else None
    lines = await table.held(link, clock, holder, held, whose=owner is None) if held else []
    rows, turns, page = _page(lines, place, guest=True)
    return words.guest(common.steps(who, "devices"), rows, turns, n=len(held), owner=owner, page=page), common.under(who, at_root=True)


async def parts(link: Link, clock: Clock, who: Who, place: Place | None, *, keep_empty: bool = True) -> screens.Parts | None:
    """(текст, панель) списка смотрящего на запомненной странице; без `keep_empty` и без устройств — экрана нет
    (после удаления последнего — главная)."""
    if common.guest(who):
        return await _guest(link, clock, who, place, keep_empty)
    return await _mine(link, clock, who, place, keep_empty)


async def _screen(ref: int, *, who: Who, link: Link, clock: Clock, place: Place | None = None, **_: Any) -> screens.Parts | None:
    return await parts(link, clock, who, place)


for _role in (CLIENT, INVITED):
    screens.register(common.LIST, _screen, role=_role)


async def on_open(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, clock: Clock, **_: Any) -> None:
    """Дверь главной, панель, листание, путь карточки: список на месте, прежний диалог закрыт."""
    try:
        shown = await parts(link, clock, who, show.origin(cb)[1])
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await state.clear()
    if shown is not None:
        await show.edit(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="client.devices.listing")
    router.callback_query(Menu.filter(F.action == "devices"))(on_open)
    router.callback_query(FriendCB.filter(F.action == "list"))(on_open)
    return router


__all__ = ["make_router", "parts"]
