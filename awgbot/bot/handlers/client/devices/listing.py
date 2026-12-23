"""listing.py — «📱 Устройства» пользователя и гостя (вид `devices` реестра): кнопка главной, листание, «⬅️ Назад»
карточки, экран после удаления. Страница — `paging`.

У пользователя — свои устройства, следом свои переданные другу (с именем держателя), следом переданные ему другом
(«· от профиля …»); у гостя — переданные ему. Значок — по причинам закрытия, видимым смотрящему (`Closure.reasons`):
тихой блокировки администратора он не видит, и значка она не даёт. Чего бот не решает: можно ли добавить ещё —
`Seat.free` (кнопки «➕ Устройство» без места нет), на связи ли устройство и чем закрыто — ответы агента.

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
from awgbot.bot.devices import read
from awgbot.bot.handlers.client.devices import common
from awgbot.bot.handlers.client.main import party_owner
from awgbot.bot.keyboards import device_row
from awgbot.bot.keyboards.devices import listing as kb
from awgbot.bot.middleware import CLIENT, INVITED
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.devices import listing as words


async def _held_items(link: Link, holder: int, held: list[Held], *, whose: bool) -> list[tuple[str, int]]:
    """Ряды переданного; `whose` — с владельцем на кнопке: у пользователя они рядом со своими, у гостя все от одного
    владельца, и он назван в шапке."""
    usage, closures = await read.held_state(link, holder, held)
    names = {int(h.device.id): party_owner(h.owner).name for h in held}
    rows = device_row.ordered(device_row.rows([h.device for h in held], usage, closures, []))
    return [(words.held_row(r.label, names[r.device]) if whose else r.label, r.device) for r in rows]


def _owner(held: list[Held]) -> Any:
    """Владелец переданного, если он один (по профилю: одинаковые имена — ещё не один человек)."""
    return party_owner(held[0].owner) if len({int(h.owner.profile) for h in held}) == 1 else None


async def _mine(link: Link, who: Who, place: Place | None, keep_empty: bool) -> screens.Parts | None:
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
    own = device_row.ordered(device_row.rows([d for d in listed if d.holder is None], got[3], got[4], []))
    out = device_row.ordered(device_row.rows([d for d in listed if d.holder is not None], got[3], got[4], lent))
    items = [(r.label, r.device) for r in own + out]
    if held:
        items += await _held_items(link, int(who.holder or 0), held, whose=True)
    used, limit = int(seat.used), int(seat.limit)
    text = words.mine(used, limit, len(held), _owner(held) if held else None, full=bool(limit) and not seat.free)
    return text, kb.mine_kb(items, paging.page_of(place, kb.SCREEN), can_add=seat.free)


async def _guest(link: Link, who: Who, place: Place | None, keep_empty: bool) -> screens.Parts | None:
    holder = int(who.holder or 0)
    held: list[Held] = await link.of(devices_api.Api, "devices").held(holder)
    if not held and not keep_empty:
        return None
    items = await _held_items(link, holder, held, whose=False) if held else []
    return (words.guest(len(held), _owner(held) if held else None),
            kb.held_kb(items, paging.page_of(place, kb.SCREEN)))


async def parts(link: Link, who: Who, place: Place | None, *, keep_empty: bool = True) -> screens.Parts | None:
    """(текст, клавиатура) списка смотрящего на запомненной странице; без `keep_empty` и без устройств — экрана нет
    (после удаления последнего — главная)."""
    if common.guest(who):
        return await _guest(link, who, place, keep_empty)
    return await _mine(link, who, place, keep_empty)


async def _screen(ref: int, *, who: Who, link: Link, place: Place | None = None, **_: Any) -> screens.Parts | None:
    return await parts(link, who, place)


for _role in (CLIENT, INVITED):
    screens.register(common.LIST, _screen, role=_role)


async def on_open(cb: CallbackQuery, state: FSMContext, who: Who, db: Db, link: Link, **_: Any) -> None:
    """«📱 Устройства» главной, листание, «⬅️ Назад» карточки: список на месте, прежний диалог закрыт."""
    try:
        shown = await parts(link, who, show.origin(cb)[1])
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
