"""gen.py — выдача настроек администратором: ряд «🔗 Ссылка / 🔳 QR / 📄 Файл» главной (свои устройства), те же кнопки
старого образца из «📱 Мои устройства», кнопки выдачи одного устройства (выбор, карточка, уведомление о новом
устройстве) и старая «Выдать конфиг» профиля. Сама выдача — общая у ролей (`bot/devices/issue`).

Под выдачу администратору идут только свои устройства. Кнопка старого образца показывает выбор всегда, с «⬅️ Назад» в
«📱 Мои устройства».

Старая «Выдать конфиг» профиля — как нажатие на профиль в списке: профиля нет (и тогда, когда он пропал между
чтениями) — всплывашка, сообщение на месте; профиль администратора или служебный — главная; иначе — карточка профиля.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.devices.model import Device
from awgbot.agent.users import api as users_api
from awgbot.bot import errors, paging, screens, show, ui
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import AdminSelfCB, ClientCB, DeviceCB, Menu
from awgbot.bot.devices import issue, read
from awgbot.bot.handlers import home
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.handlers.admin.profiles import card as profile_card
from awgbot.bot.keyboards import issue as issue_kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import issue as words
from awgbot.render.clock import Clock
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


async def on_gen_for(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link,
                     clock: Clock, **data: Any) -> None:
    """Старая «Выдать конфиг» профиля — как нажатие на профиль в списке (шапка модуля)."""
    await state.clear()
    try:
        p = await link.of(users_api.Api, "users").get(callback_data.client_id)
        # профиль удалили между первым чтением и пачкой карточки — как если бы его не было с начала
        shown = None if p.admin or p.service else await profile_card.parts(link, clock, p)
    except RemoteError as e:
        await errors.refused(cb, e, common.PROFILE_GONE)
        return
    if shown is None:
        place = show.origin(cb)[1]
        shown = await home.render_main(**screens.context(data, place=place, state=state, db=db, link=link,
                                                         clock=clock))
    if shown is not None:
        await show.edit(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.devices.gen")
    router.callback_query(Menu.filter(F.action.in_(issue_kb.ACTIONS)))(on_menu)
    router.callback_query(AdminSelfCB.filter(F.action.in_(issue_kb.ACTIONS)))(on_self)
    router.callback_query(DeviceCB.filter(F.action.in_(issue_kb.ACTIONS)))(on_device)
    router.callback_query(ClientCB.filter(F.action == "gen_for"))(on_gen_for)
    return router


__all__ = ["make_router", "on_device", "on_gen_for", "on_menu", "on_self", "way"]
