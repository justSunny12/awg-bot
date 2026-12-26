"""tunnel.py — «🔀 Адреса в туннеле»: адреса своей сети в туннеле, какими их знает шлюз (последнее слово сервера ему),
страницами по десять. Вход — «и ещё N» в подробностях VPN за шлюзом.

Знает их только шлюз: не ответил — путь и «нет связи», а не пустой список. Шлюз другой линии выпусков не
спрашивается — сказано, что его сначала обновить.
"""
from __future__ import annotations

import asyncio
from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.bot import paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.keyboards.gateways import tunnel as keys
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.render.gateways import terms
from awgbot.render.gateways import tunnel as words


async def _seen(link: Link, slot: int) -> tuple[Slot, Server | None]:
    row, there = await asyncio.gather(link.of(slots_api.Api, "slots").get(slot),
                                      reads.tried(link.of(channel_api.Api, "gw.channel", to=slot).server()))
    return row, common.far(there) if row.usable else None


def _parts(row: Slot, server: Server | None, place: Place | None) -> screens.Parts:
    slot = int(row.id)
    steps = kb.path_of(slot, terms.name(slot, str(row.name)))
    nets = [] if server is None else [str(n) for n in server.lan_virtual]
    if not row.usable or server is None or not nets:
        why = terms.OTHER_LINE if not row.usable else terms.NO_LINK if server is None else words.EMPTY
        return words.none(steps, why), common.under()
    chunk, cur, total = paging.cut(nets, paging.page_of(place, keys.SCREEN, slot), paging.ROWS, paging.ROWS)
    return words.page(steps, chunk, keys.turns(slot, cur, total), count=len(nets), at=(cur, total)), common.under()


async def _screen(slot: int, *, link: Link, place: Place | None = None, **_: Any) -> screens.Parts:
    row, server = await _seen(link, slot)
    return _parts(row, server, place)


screens.register(kb.TUNNEL_KIND, _screen, role=ADMIN)


async def on_open(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    slot, place = callback_data.slot, show.origin(cb)[1]
    await common.opened(cb, db, state, dict(data, link=link), lambda: _screen(slot, link=link, place=place))


def make_router() -> Router:
    router = Router(name="admin.gateways.tunnel")
    router.callback_query(GwSlotCB.filter(F.action == kb.TUNNEL))(on_open)
    return router


__all__ = ["make_router"]
