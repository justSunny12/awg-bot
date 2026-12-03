"""gen.py — выдача конфига администратором: ряд «🔗 Ссылка / 🔳 QR / 📄 Файл» главной (свои устройства), те же кнопки
старого образца из «📱 Мои устройства», кнопки выдачи одного устройства (выбор, карточка, уведомление о новом
устройстве) и старая «Выдать конфиг» профиля.

С главной: свои устройства без стоящих в слотах шлюзов (их конфиг едет только в конфигурации шлюза — кнопка обещала
бы лишнее); нет ни одного — всплывашка; одно — сразу выдача, подписи не читаются; несколько — выбор, подписи второй
пачкой. Кнопка старого образца показывает выбор всегда, с «⬅️ Назад» в «📱 Мои устройства».

Выдача одного устройства: устройство без закрытого ключа на сервере — диалог «удали и добавь заново» на месте; иначе
конфиг читается до того, как нажатое уходит: любой отказ — всплывашка с причиной, меню на месте, ничего не удалено.
Удалось — нажатое прочь, содержимое с «⬅️ В меню» — живое меню. Действий раздел здесь не зовёт.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.configs import api as configs_api
from awgbot.agent.configs.model import GATEWAY, NO_KEY
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import errors, issue, paging, reads, screens, show, ui
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import AdminSelfCB, ClientCB, DeviceCB, Menu
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.keyboards import device_row
from awgbot.bot.keyboards import issue as issue_kb
from awgbot.bot.keyboards.devices import gen as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import device_label
from awgbot.render import issue as words
from awgbot.render.devices import terms
from awgbot.render.textfmt.atoms import Toast

# отказы выдачи: устройства нет, оно в слоте шлюза, ключа у сервера нет
REFUSED = {**common.GONE, GATEWAY: terms.GATEWAY_LOCKED, NO_KEY: words.NO_KEY}


def _title(d: Device) -> str:
    return device_label.title(d.name, keyed=d.keyed, address=d.address)


async def _issuable(link: Link, who: Who) -> list[Device]:
    """Свои устройства администратора под выдачу — без стоящих в слотах шлюзов."""
    if who.profile is None:
        return []
    return [d for d in await reads.devices_all(link, int(who.profile)) if not d.gateway]


async def _pick(cb: CallbackQuery, db: Db, link: Link, who: Who, devices: list[Device], action: str,
                exit_: ui.Button) -> None:
    """Выбор устройства под выдачу: значки и держатели — второй пачкой."""
    n = int(who.profile or 0)
    got = reads.batch_ok(await link.batch(
        link.of(traffic_api.Api, "traffic").of_devices.call(n), link.of(blocks_api.Api, "blocks").devices.call(n),
        link.of(devices_api.Api, "devices").lent.call(n)), NO_PROFILE)
    rows = device_row.rows(devices, got[0], got[1], got[2])
    chat = show.origin(cb)[1]
    await show.edit(cb, db, words.pick_header(issue_kb.kind(action)),
                    kb.pick_device(rows, action, render=str(cb.data or ""), page=paging.page_of(chat, kb.SCREEN),
                                   exit_=exit_))
    await cb.answer()


async def _issue(cb: CallbackQuery, db: Db, link: Link, d: Device, action: str) -> None:
    """Выдача одного устройства. Отказ чтения конфига — наружу, до того как нажатое ушло."""
    if not d.keyed:
        await show.edit(cb, db, words.unmanaged(_title(d)), kb.unmanaged_device_dialog(int(d.id)))
        await cb.answer()
        return
    cfg = await link.of(configs_api.Api, "configs").of_device(int(d.id))
    target = cb.message
    if not isinstance(target, Message):
        raise RuntimeError("callback query without an accessible message")
    await show.drop_message(cb, db)
    await issue.send(target, db, cfg, _title(d), issue_kb.kind(action), finisher=issue_kb.finisher())
    await cb.answer()


async def on_menu(cb: CallbackQuery, callback_data: Menu, db: Db, link: Link, who: Who, **data: Any) -> None:
    """Ряд выдачи главной — своим устройствам."""
    try:
        devices = await _issuable(link, who)
        if not devices:
            await cb.answer(Toast.add_device_first, show_alert=True)
            return
        if len(devices) == 1:
            await _issue(cb, db, link, devices[0], callback_data.action)
            return
        await _pick(cb, db, link, who, devices, callback_data.action, ui.to_menu(Menu(action="main")))
    except RemoteError as e:
        await errors.refused(cb, e, REFUSED)


async def on_self(cb: CallbackQuery, callback_data: AdminSelfCB, db: Db, link: Link, who: Who, **data: Any) -> None:
    """Кнопка старого образца из «📱 Мои устройства» — выбор своего устройства, и при одном."""
    try:
        devices = await _issuable(link, who)
        if not devices:
            await cb.answer(Toast.add_device_first, show_alert=True)
            return
        await _pick(cb, db, link, who, devices, callback_data.action, ui.back(Menu(action="devices")))
    except RemoteError as e:
        await errors.refused(cb, e, REFUSED)


async def on_device(cb: CallbackQuery, callback_data: DeviceCB, db: Db, link: Link, **data: Any) -> None:
    """Выдача одного устройства — из выбора, карточки, уведомления."""
    try:
        d = await common.device(link, callback_data.device_id)
        await _issue(cb, db, link, d, callback_data.action)
    except RemoteError as e:
        await errors.refused(cb, e, REFUSED)


async def on_gen_for(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, **data: Any) -> None:
    """Старая «Выдать конфиг» профиля — карточка профиля на месте (у профиля администратора — главная); профиль пропал
    между чтениями — главная, как у любого экрана реестра, которого нет."""
    await state.clear()
    chat = show.origin(cb)[1]
    parts = await screens.render(common.PROFILE, callback_data.client_id, data, chat_id=chat, state=state, db=db)
    if parts is None:
        parts = await screens.render("main", 0, data, chat_id=chat, state=state, db=db)
    if parts is not None:
        await show.edit(cb, db, *parts)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.devices.gen")
    router.callback_query(Menu.filter(F.action.in_(issue_kb.ACTIONS)))(on_menu)
    router.callback_query(AdminSelfCB.filter(F.action.in_(issue_kb.ACTIONS)))(on_self)
    router.callback_query(DeviceCB.filter(F.action.in_(issue_kb.ACTIONS)))(on_device)
    router.callback_query(ClientCB.filter(F.action == "gen_for"))(on_gen_for)
    return router


__all__ = ["REFUSED", "make_router", "on_device", "on_gen_for", "on_menu", "on_self"]
