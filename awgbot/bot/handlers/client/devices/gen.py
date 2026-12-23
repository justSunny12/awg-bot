"""gen.py — выдача настроек пользователю и гостю: ряд «🔗 Ссылка / 🔳 QR / 📄 Файл» главной (одно устройство — сразу,
несколько — выбор), кнопки выдачи одного устройства (выбор, карточка, уведомление о новом устройстве). Сама выдача —
общая у ролей (`bot/devices/issue`); раздел называет только свою дорогу (`common.way`): данные кнопок, главную,
слова «выдавать нечего» и выход под выданным.

Под выдачу пользователю — свои устройства без шлюзов и переданные ему другом, гостю — переданные. Отказ выдачи —
всплывашка с причиной, меню на месте.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import DeviceCB, FriendCB, Menu
from awgbot.bot.devices import issue
from awgbot.bot.handlers.client.devices import common
from awgbot.bot.keyboards import issue as issue_kb
from awgbot.bot.store import Db


async def on_menu(cb: CallbackQuery, callback_data: Menu, state: FSMContext, db: Db, link: Link, who: Who,
                  **_: Any) -> None:
    """Ряд выдачи главной пользователя."""
    await issue.start(cb, db, state, link, who, callback_data.action, common.way(who))


async def on_device(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, db: Db, link: Link, who: Who,
                    **_: Any) -> None:
    """Выдача одного устройства пользователю — из выбора, карточки, уведомления."""
    await issue.one(cb, db, state, link, callback_data.device_id, callback_data.action, common.way(who))


async def on_friend(cb: CallbackQuery, callback_data: FriendCB, state: FSMContext, db: Db, link: Link, who: Who,
                    **_: Any) -> None:
    """Ряд выдачи гостя: без номера — с главной, с номером — одному устройству (выбор, карточка)."""
    if callback_data.device_id:
        await issue.one(cb, db, state, link, callback_data.device_id, callback_data.action, common.way(who))
    else:
        await issue.start(cb, db, state, link, who, callback_data.action, common.way(who))


def make_router() -> Router:
    router = Router(name="client.devices.gen")
    router.callback_query(Menu.filter(F.action.in_(issue_kb.ACTIONS)))(on_menu)
    router.callback_query(DeviceCB.filter(F.action.in_(issue_kb.ACTIONS)))(on_device)
    router.callback_query(FriendCB.filter(F.action.in_(issue_kb.ACTIONS)))(on_friend)
    return router


__all__ = ["make_router"]
