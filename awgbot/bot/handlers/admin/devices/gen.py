"""gen.py — выдача настроек администратором: кнопки «🔗 Ссылка / 🔳 QR / 📄 Файл» одного устройства — главная, карточка,
«✅ Устройство создано», уведомление о новом устройстве. Сама выдача — общая у ролей (`bot/devices/issue`).

Выбора «для какого устройства?» у администратора нет: выдача стоит у самого устройства. Кнопки прежнего выбора ведут в
«📱 Мои устройства» (`mine`), выдача устройству без ключа — на его карточку: она говорит, что делать.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.devices.model import Device
from awgbot.bot import screens
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import DeviceCB, Menu
from awgbot.bot.devices import card, issue
from awgbot.bot.keyboards import issue as issue_kb
from awgbot.bot.store import Db
from awgbot.render.clock import Clock

MAIN = Menu(action="main")


async def on_device(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, db: Db, link: Link, who: Who,
                    clock: Clock, arrows: bool = False, gateways: bool = False, **_: Any) -> None:
    async def keyless(d: Device) -> screens.Parts:
        return card.parts(clock, await card.seen(link, who, int(d.id)), arrows=arrows, gateways=gateways)
    await issue.one(cb, db, state, link, callback_data.device_id, callback_data.action,
                    issue.Way(menu=MAIN, keyless=keyless, finisher=lambda _d, _k: issue_kb.finisher(MAIN)))


def make_router() -> Router:
    router = Router(name="admin.devices.gen")
    router.callback_query(DeviceCB.filter(F.action.in_(issue_kb.ACTIONS)))(on_device)
    return router


__all__ = ["make_router", "on_device"]
