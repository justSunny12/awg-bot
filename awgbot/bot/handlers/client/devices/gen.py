"""gen.py — выдача настроек пользователю и гостю: ряд «🔗 Ссылка / 🔳 QR / 📄 Файл» главной (одно устройство — сразу,
несколько — выбор), кнопки выдачи одного устройства (выбор, карточка, уведомление о новом устройстве). Сама выдача —
общая у ролей (`bot/devices/issue`); раздел называет только свою дорогу (`way`): выбор, главную, карточку вместо
выдачи устройству, добавленному не ботом, слова «выдавать нечего» и что стоит под ключом — гайд и выход.

Под выдачу пользователю — свои устройства без шлюзов и отданных другу и переданные ему, гостю — переданные. Отказ
выдачи — всплывашка с причиной, меню на месте.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.devices.model import Device
from awgbot.bot import paging, screens, show, ui
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import DeviceCB, FriendCB, Menu
from awgbot.bot.devices import issue, read, table
from awgbot.bot.handlers.client.devices import card, common
from awgbot.bot.keyboards import common as kb
from awgbot.bot.keyboards import issue as issue_kb
from awgbot.bot.store import Db
from awgbot.render import issue as words
from awgbot.render.clock import Clock
from awgbot.render.devices import gen as gen_words
from awgbot.render.devices import terms
from awgbot.render.textfmt.atoms import Toast
from awgbot.render.textfmt.fit import Step


def way(cb: CallbackQuery, link: Link, clock: Clock, who: Who) -> issue.Way:
    """Выдача глазами роли."""
    async def pick(found: read.Stock, action: str) -> screens.Parts:
        rows: list[table.Line] = []
        if found.own:
            usage, closures = await read.own_state(link, int(who.profile or 0))
            rows += table.lines(found.own, usage, closures, table.seen(clock, usage))
        if found.held:
            rows += await table.held(link, clock, int(who.holder or 0), found.held, whose=True)
        chunk, cur, total = paging.cut(rows, paging.page_of(show.origin(cb)[1], issue_kb.SCREEN))
        return (gen_words.pick((*common.steps(who), Step(words.label(issue_kb.kind(action)))),
                             [(ui.word(r.label, common.gen(who, action, r.device)), right) for r, right in chunk],
                             kb.turns(issue_kb.SCREEN, 0, cur, total, str(cb.data or "")), (cur, total)),
                common.under(who, at_root=False, section="home"))

    async def keyless(d: Device) -> screens.Parts:
        return await card.parts(link, clock, who, int(d.id))
    home = common.home(who)
    def mine(d: Device) -> bool:
        """Своё, пока не отдано другу, или переданное смотрящему: ключ отданного — у того, кто им пользуется."""
        return d.holder == who.holder if d.holder is not None else True
    return issue.Way(menu=home, mine=mine, nothing=terms.NOTHING_HELD if common.guest(who) else Toast.add_device_first, pick=pick,
                     keyless=keyless, finisher=lambda device, kind: issue_kb.finisher(home, device, kind))


async def on_menu(cb: CallbackQuery, callback_data: Menu, state: FSMContext, db: Db, link: Link, who: Who,
                  clock: Clock, **_: Any) -> None:
    """Ряд выдачи главной пользователя."""
    await issue.start(cb, db, state, link, who, callback_data.action, way(cb, link, clock, who))


async def on_device(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, db: Db, link: Link, who: Who,
                    clock: Clock, **_: Any) -> None:
    """Выдача одного устройства пользователю — из выбора, карточки, уведомления."""
    await issue.one(cb, db, state, link, callback_data.device_id, callback_data.action, way(cb, link, clock, who))


async def on_friend(cb: CallbackQuery, callback_data: FriendCB, state: FSMContext, db: Db, link: Link, who: Who,
                    clock: Clock, **_: Any) -> None:
    """Ряд выдачи гостя: без номера — с главной, с номером — одному устройству (выбор, карточка)."""
    if callback_data.device_id:
        await issue.one(cb, db, state, link, callback_data.device_id, callback_data.action, way(cb, link, clock, who))
    else:
        await issue.start(cb, db, state, link, who, callback_data.action, way(cb, link, clock, who))


def make_router() -> Router:
    router = Router(name="client.devices.gen")
    router.callback_query(Menu.filter(F.action.in_(issue_kb.ACTIONS)))(on_menu)
    router.callback_query(DeviceCB.filter(F.action.in_(issue_kb.ACTIONS)))(on_device)
    router.callback_query(FriendCB.filter(F.action.in_(issue_kb.ACTIONS)))(on_friend)
    return router


__all__ = ["make_router", "way"]
