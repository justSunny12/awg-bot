"""peers.py — «🔗 Связь подсетей»: адреса в туннеле всех шлюзов с VPN за шлюзом, страницами по десять шлюзов. Вход —
«и ещё N» у шлюза в «🛰 Шлюзы» и ссылка `list-peernets` отправленных сообщений (вид реестра — тот же). Слот чужой линии
выпусков соседом не бывает: его нет и здесь. Связи нет — почему, словами; страница помнится.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import PeerNets, Slot
from awgbot.bot import paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import peers as kb
from awgbot.bot.keyboards.gateways import terms
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.render.gateways import peers as words
from awgbot.render.gateways.terms import name


def _parts(peers: PeerNets, rows: list[Slot], place: Place | None, gateways: bool) -> screens.Parts:
    steps = terms.path(gateways)
    if peers.state != "ok":
        return words.none(steps, words.OFF if peers.state == "off" else words.FEW), common.under(gateways)
    named = {int(s.id): s for s in rows}
    chunk, cur, total = paging.cut(peers.slots, paging.page_of(place, kb.SCREEN))
    cells = []
    for p in chunk:
        n = int(p.slot)
        slot = named.get(n)
        label = name(n, "" if slot is None else str(slot.name), "" if slot is None else str(slot.label))
        cells.append((words.gateway(kb.card(n, label)), words.twins(str(t) for t in p.twins)))
    return (words.page(steps, cells, kb.turns(cur, total), count=len(peers.slots), at=(cur, total)),
            common.under(gateways))


async def _screen(_ref: int, *, link: Link, place: Place | None = None, gateways: bool = False, **_: Any) -> screens.Parts:
    slots = link.of(slots_api.Api, "slots")
    peers, rows = reads.batch_ok(await link.batch(slots.peer_nets.call(), slots.list.call()), "")
    return _parts(peers, rows, place, gateways)


screens.register(terms.PEERS_KIND, _screen, role=ADMIN)


async def on_open(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link,
                  gateways: bool = False, **data: Any) -> None:
    """«и ещё N» и листание: список на месте сообщения."""
    place = show.origin(cb)[1]
    await common.opened(cb, db, state, dict(data, link=link, gateways=gateways),
                        lambda: _screen(0, link=link, place=place, gateways=gateways))


def make_router() -> Router:
    router = Router(name="admin.gateways.peers")
    router.callback_query(GwSlotCB.filter(F.action == terms.PEERS))(on_open)
    return router


__all__ = ["make_router"]
