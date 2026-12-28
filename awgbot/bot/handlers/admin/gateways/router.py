"""router.py — команды роутеру для VPN за шлюзом: один экран на месте нажатого, рецепты MikroTik и OpenWRT — под катами,
«Готово» — на экран VPN за шлюзом. Панели разделов под ним нет: это шаг, а не место.

Открывают его два пути: сразу после включения режима (`issue`) и словом «настроить» экрана. Сразу после включения под
командами есть «Отмена»: режим выключается, а подсеть, записанная вместе с ним, убирается — всё, как было до вопроса. У уже
работающего режима её нет: выключают его со своего экрана, с вопросом.

Подсеть знает сервер — она есть и без связи; в командах — первая, и при нескольких так и сказано. Адрес шлюза знает только
шлюз: после включения его принёс вопрос, иначе шлюз спрашивается рядом с чтением сервера и с пределом — зависший экран не
держит. Адрес ищется по подсети среди тех, где шлюз стоит: настройки он мог ещё не применить. Не узнан — в командах
заглушка, и сказано, что подставить. Шлюз другой линии выпусков не спрашивается.
"""
from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import NO_SLOT, Slot
from awgbot.bot import dialog, outcome, screens, show, ui
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import router as keys
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.gateways import router as words
from awgbot.render.gateways import terms
from awgbot.render.textfmt.atoms import Toast


@dataclass(frozen=True)
class Seen:
    """`addr` — адрес шлюза в первой подсети; пусто — не узнан."""
    slot: Slot
    nets: Sequence[str]
    addr: str


async def _seen(link: Link, slot: int, addr: str) -> Seen:
    here = link.of(slots_api.Api, "slots").get(slot)
    if addr:
        row = await here
        return Seen(row, [str(n) for n in row.lan_subnets], addr if row.usable else "")
    row, far = await asyncio.gather(here, common.standing(link, slot))
    nets = [str(n) for n in row.lan_subnets]
    if far is None or not row.usable or not nets:
        return Seen(row, nets, "")
    return Seen(row, nets, common.seat_in(far.seats, nets[0]) or ("" if far.addr is None else str(far.addr)))


def _shown(s: Seen, title: str, undo: str | None) -> screens.Parts:
    notes = [*([words.FIRST_ONLY] if len(s.nets) > 1 else []), *([] if s.slot.usable else [terms.OTHER_LINE])]
    return (words.page(title, s.nets[0] if s.nets else "", s.addr, notes, keys.answers(int(s.slot.id), undo)), ui.rows())


async def issue(cb: CallbackQuery, db: Db, data: Mapping[str, Any], slot: int, *, wrote: bool, addr: str, toast: str = "",
                alert: bool = False, state: FSMContext | None = None) -> None:
    """Исход включения VPN за шлюзом: команды на месте нажатого с исходом (`outcome.done_here`). `wrote` — вместе с
    режимом записана подсеть, `addr` — адрес, узнанный вопросом. Не собралось — исход скажет главная."""
    parts: screens.Parts | None
    try:
        parts = _shown(await _seen(data["link"], slot, addr), words.TITLE_ON, keys.NET if wrote else "")
    except RemoteError:
        parts = None

    async def ready() -> screens.Parts | None:
        return parts
    await outcome.done_here(cb, db, ready, data, toast=toast, alert=alert, trace=toast, state=state)


async def on_open(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    slot = callback_data.slot

    async def build() -> screens.Parts:
        return _shown(await _seen(link, slot, ""), words.TITLE, None)
    await common.opened(cb, db, state, dict(data, link=link), build)


async def on_undo(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  **data: Any) -> None:
    """«Отмена» под командами: режим выключается, записанная вместе с ним подсеть убирается; выключен уже — так и сказано."""
    slot, ctx = callback_data.slot, dict(data, link=link, clock=clock)
    slots, vpn = link.of(slots_api.Api, "slots"), (kb.VPN_KIND, slot)
    try:
        async with dialog.pressing(state, show.origin(cb)[2]):
            row = await slots.get(slot)
            if row.lan_mode:
                net = str(row.lan_subnets[0]) if callback_data.val == keys.NET and len(row.lan_subnets) == 1 else None
                await slots.lan_mode(slot, False, net)
    except dialog.Taken:
        await cb.answer(Toast.stale)
        return
    except RemoteError as e:
        if not await common.refused(cb, db, state, ctx, e, vpn):
            raise
        return
    await state.clear()
    said = words.UNDONE if row.lan_mode else words.UNDONE_BEFORE
    await outcome.done_here(cb, db, vpn, ctx, toast=said, trace=said, state=state)


def make_router() -> Router:
    router = Router(name="admin.gateways.router")
    router.callback_query(GwSlotCB.filter(F.action == kb.ROUTER))(on_open)
    router.callback_query(GwSlotCB.filter(F.action == keys.UNDO))(on_undo)
    return router


__all__ = ["issue", "make_router"]
