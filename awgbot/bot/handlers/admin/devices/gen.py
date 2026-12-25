"""gen.py — выдача настроек администратором: ряд «🔗 Ссылка / 🔳 QR / 📄 Файл» главной (свои устройства), те же кнопки
старого образца из «📱 Мои устройства», кнопки выдачи одного устройства (выбор, карточка, уведомление о новом
устройстве). Сама выдача — общая у ролей (`bot/devices/issue`).

Под выдачу администратору идут только свои устройства. Кнопка старого образца показывает выбор всегда, с «⬅️ Назад» в
«📱 Мои устройства».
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
from awgbot.bot.callbacks import AdminSelfCB, DeviceCB, Menu
from awgbot.bot.devices import issue, read
from awgbot.bot.keyboards import issue as issue_kb
from awgbot.bot.store import Db
from awgbot.render import issue as words
from awgbot.render.textfmt.atoms import Toast

MAIN = Menu(action="main")


def way(cb: CallbackQuery, link: Link, who: Who, exit_: ui.Button | None = None) -> issue.Way:
    """Выдача администратору; `exit_` — выход выбора, без него — главная."""
    async def pick(found: read.Stock, action: str) -> screens.Parts:
        return words.pick_header(issue_kb.kind(action)), issue_kb.pick(
            await read.rows(link, who, found), lambda device: DeviceCB(action=action, device_id=device),
            render=str(cb.data or ""), page=paging.page_of(show.origin(cb)[1], issue_kb.SCREEN), exit_=exit_ or ui.to_menu(MAIN))

    async def keyless(d: Device) -> screens.Parts:
        return words.unmanaged(issue.title(d)), issue_kb.unmanaged(int(d.id), MAIN)
    return issue.Way(menu=MAIN, nothing=Toast.add_device_first, pick=pick, keyless=keyless, held=False,
                     finisher=issue_kb.finisher(MAIN, guide=False))


async def on_menu(cb: CallbackQuery, callback_data: Menu, state: FSMContext, db: Db, link: Link, who: Who,
                  **data: Any) -> None:
    """Ряд выдачи главной — своим устройствам."""
    await issue.start(cb, db, state, link, who, callback_data.action, way(cb, link, who))


async def on_self(cb: CallbackQuery, callback_data: AdminSelfCB, db: Db, link: Link, who: Who, **data: Any) -> None:
    """Кнопка старого образца из «📱 Мои устройства» — выбор своего устройства, и при одном."""
    await issue.choose(cb, db, link, who, callback_data.action,
                       way(cb, link, who, ui.back(Menu(action="devices"))))


async def on_device(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, db: Db, link: Link, who: Who,
                    **data: Any) -> None:
    """Выдача одного устройства — из выбора, карточки, уведомления."""
    await issue.one(cb, db, state, link, callback_data.device_id, callback_data.action, way(cb, link, who))


def make_router() -> Router:
    router = Router(name="admin.devices.gen")
    router.callback_query(Menu.filter(F.action.in_(issue_kb.ACTIONS)))(on_menu)
    router.callback_query(AdminSelfCB.filter(F.action.in_(issue_kb.ACTIONS)))(on_self)
    router.callback_query(DeviceCB.filter(F.action.in_(issue_kb.ACTIONS)))(on_device)
    return router


__all__ = ["make_router", "on_device", "on_menu", "on_self", "way"]
