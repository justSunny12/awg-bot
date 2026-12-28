"""mine.py — «📱 Мои устройства» администратора: кнопка главной, кнопки прежнего образца («свои устройства», выдача
с главной и из них) и вид `devices` реестра экранов («Отмена» и отказ добавления, экран после удаления своего). Страница — `paging`.

Одна таблица: шлюзы — сверху, их открывает карточка шлюза; следом устройства со связью, переданное — у кого оно. Шлюзы —
из перечня слотов, а не из устройств: дверь ведёт в слот.

Профиль администратора — из входа (`Who.profile`): его заводит шаг старта, читать его отдельно не нужно. Места,
первая страница устройств, подписи строк и слоты — одной пачкой; остальные страницы — курсором. Чего бот не решает: можно
ли добавить ещё устройство — `Seat.free` (кнопки «➕ Устройство» нет, когда места нет); на связи ли устройство и чем
закрыто — ответы агента.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Seat
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import AdminSelfCB, Menu
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.keyboards.bar import bar, steps
from awgbot.bot.keyboards.devices import mine as kb
from awgbot.bot.keyboards.issue import ACTIONS
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.profiles import card
from awgbot.bot.store import Db
from awgbot.render.clock import Clock
from awgbot.render.devices import mine as words


async def parts(link: Link, clock: Clock, profile: int, place: Place | None, *, gateways: bool) -> screens.Parts:
    """(текст, панель) своих устройств администратора (`profile` — его профиль) на запомненной странице чата; `gateways` —
    «🛰» в панели."""
    devices = link.of(devices_api.Api, "devices")
    got = reads.batch_ok(await link.batch(
        devices.seats.call(profile), devices.list.call(profile, 0, reads.PAGE), devices.lent.call(profile),
        link.of(traffic_api.Api, "traffic").of_devices.call(profile),
        link.of(blocks_api.Api, "blocks").devices.call(profile), link.of(slots_api.Api, "slots").list.call()), NO_PROFILE)
    seat: Seat = got[0]
    slots: list[Slot] = got[5]
    plain = [d for d in await reads.devices_all(link, profile, got[1]) if not d.gateway]
    rows = [(kb.gateway(int(s.id), words.gateway(s.name, int(s.id))), words.GATEWAY) for s in slots]
    rows += card.rows(clock, plain, got[3], got[4], got[2])
    chunk, cur, total = paging.cut(rows, paging.page_of(place, kb.SCREEN))
    used, limit = int(seat.used), int(seat.limit)
    text = words.page(steps(ADMIN), chunk, kb.turns(cur, total), kb.add(first=not rows) if seat.free else "", used=used,
                      limit=limit, full=bool(limit) and not seat.free, at=(cur, total))
    under = bar(ADMIN, "home", gateways=gateways, at_root=False)
    assert under is not None
    return text, under


async def _screen(ref: int, *, link: Link, clock: Clock, who: Who | None = None, place: Place | None = None,
                  gateways: bool = False, **_: Any) -> screens.Parts | None:
    """Вид `devices`: профиля у администратора нет — экрана нет (вызывающий покажет главную)."""
    if who is None or who.profile is None:
        return None
    return await parts(link, clock, int(who.profile), place, gateways=gateways)


screens.register(common.MINE, _screen, role=ADMIN)


async def on_open(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, who: Who, clock: Clock,
                  gateways: bool = False, **_: Any) -> None:
    """«Все устройства» главной, листание и кнопки прежнего образца: список на месте сообщения, прежний диалог закрыт."""
    shown = None if who.profile is None else await parts(link, clock, int(who.profile), show.origin(cb)[1],
                                                                  gateways=gateways)
    await state.clear()                  # после чтений: отказ не закрывает открытый ввод, экран же не открылся
    if shown is not None:
        await show.edit(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.devices.mine")
    router.callback_query(Menu.filter(F.action.in_((kb.SCREEN, *ACTIONS))))(on_open)
    router.callback_query(AdminSelfCB.filter(F.action.in_((kb.SCREEN, *ACTIONS))))(on_open)
    return router


__all__ = ["make_router", "on_open", "parts"]
