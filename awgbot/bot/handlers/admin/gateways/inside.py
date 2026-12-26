"""inside.py — «🛡 SSH изнутри»: подсети, которым SSH шлюза открыт мимо фильтра, когда в строку «🛡 SSH-доступ» они не
встают. Читает агент шлюза (`gw.sshaccess.always`, со службой хоста шлюза): не ответил — «не узнать», а не «подсетей нет».
"""
from __future__ import annotations

import asyncio
from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.gw.sshaccess import api as gw_api
from awgbot.agent.slots import api as slots_api
from awgbot.bot import reads, screens
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.store import Db
from awgbot.render.gateways import inside as words
from awgbot.render.gateways import terms as gw
from awgbot.render.settings.terms import code
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step



async def _screen(slot: int, *, link: Link, **_: Any) -> screens.Parts:
    row, got = await asyncio.gather(
        link.of(slots_api.Api, "slots").get(slot),
        reads.tried(link.of(gw_api.Api, "gw.sshaccess", to=slot).always(), limit=common.SLOW_READ))
    name = gw.name(slot, row.name, row.label)
    head = rich.path(*kb.path_of(slot, name, (kb.SSH, gw.step(gw.SSH))), Step(gw.step(words.TITLE)))
    always = common.far(got) if row.usable else None
    if always is None:
        return head + rich.para(words.UNKNOWN if row.usable else gw.OTHER_LINE), common.under()
    rows = [(code(n), words.LAN) for n in always.lan] + [(code(n), words.PEER) for n in always.peer_nets]
    return head + (rich.facts(rows) if rows else rich.para(words.NONE)), common.under()


screens.register(kb.SSH_INSIDE_KIND, _screen, role=ADMIN)


async def on_open(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    await common.opened(cb, db, state, dict(data, link=link), lambda: _screen(callback_data.slot, link=link))


def make_router() -> Router:
    router = Router(name="admin.gateways.inside")
    router.callback_query(GwSlotCB.filter(F.action == kb.SSH_INSIDE))(on_open)
    return router


__all__ = ["make_router"]
