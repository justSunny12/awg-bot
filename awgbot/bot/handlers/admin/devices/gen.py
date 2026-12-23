"""gen.py — выдача конфига администратором: ряд «🔗 Ссылка / 🔳 QR / 📄 Файл» главной (свои устройства), те же кнопки
старого образца из «📱 Мои устройства», кнопки выдачи одного устройства (выбор, карточка, уведомление о новом
устройстве) и старая «Выдать конфиг» профиля.

С главной: свои устройства без стоящих в слотах шлюзов (их конфиг едет только в конфигурации шлюза — кнопка обещала
бы лишнее); нет ни одного — всплывашка; одно — сразу выдача, подписи не читаются; несколько — выбор, подписи второй
пачкой. Кнопка старого образца показывает выбор всегда, с «⬅️ Назад» в «📱 Мои устройства».

Подписи выбора — как в прежней версии: значок по причинам закрытия, видимым владельцу (`DeviceClosure.shown`: тихая
блокировка администратором значка «⛔» не даёт), без держателя у переданного; порядок — общий порядок списков.

Выдача одного устройства: устройство без закрытого ключа на сервере — диалог «удали и добавь заново» на месте; иначе
конфиг читается до того, как нажатое уходит: любой отказ — всплывашка с причиной, меню на месте, ничего не удалено.
Удалось — нажатое прочь, содержимое с «⬅️ В меню» — живое меню. Действий раздел здесь не зовёт. Секрет уходит
на нажатие один раз: обновления чата разбираются параллельно, и нажатое берётся первым шагом, до чтений агента
(`dialog.pressing`); второе нажатие того же сообщения — пока первое читает, выдаёт и после выдачи — получает только
всплывашку устаревшей кнопки: новая главная погасила бы только что выданное, и ключ остался бы в чате без выхода.
Отказ до ухода нажатого снимает взятие — повтор выдаёт; после — не снимает. Нажатого в чате уже нет — выдачи нет.

Старая «Выдать конфиг» профиля — как нажатие на профиль в списке: профиля нет (и тогда, когда он пропал между
чтениями) — всплывашка, сообщение на месте; профиль администратора или служебный — главная; иначе — карточка профиля.
"""
from __future__ import annotations

import dataclasses
from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import DeviceClosure
from awgbot.agent.configs import api as configs_api
from awgbot.agent.configs.model import GATEWAY, NO_KEY
from awgbot.agent.devices.model import Device
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import dialog, errors, issue, paging, reads, screens, show, ui
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import AdminSelfCB, ClientCB, DeviceCB, Menu
from awgbot.bot.handlers import home
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.handlers.admin.profiles import card as profile_card
from awgbot.bot.keyboards import device_row
from awgbot.bot.keyboards import issue as issue_kb
from awgbot.bot.keyboards.devices import gen as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import device_label
from awgbot.render import chat as chat_words
from awgbot.render import issue as words
from awgbot.render.clock import Clock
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


def _shown(closures: list[DeviceClosure]) -> list[DeviceClosure]:
    """Причины закрытия глазами владельца: выбор — экран выдачи своего устройства, и значок на нём тот же, что видел
    бы владелец, а не администратор в списках."""
    return [dataclasses.replace(c, reasons=list(c.shown)) for c in closures]


async def _pick(cb: CallbackQuery, db: Db, link: Link, who: Who, devices: list[Device], action: str,
                exit_: ui.Button) -> None:
    """Выбор устройства под выдачу: значки — второй пачкой; держатель на кнопке выбора не пишется, его не читаем."""
    n = int(who.profile or 0)
    got = reads.batch_ok(await link.batch(
        link.of(traffic_api.Api, "traffic").of_devices.call(n), link.of(blocks_api.Api, "blocks").devices.call(n)),
        NO_PROFILE)
    rows = device_row.ordered(device_row.rows(devices, got[0], _shown(got[1]), []))
    place = show.origin(cb)[1]
    await show.edit(cb, db, words.pick_header(issue_kb.kind(action)),
                    kb.pick_device(rows, action, render=str(cb.data or ""), page=paging.page_of(place, kb.SCREEN),
                                   exit_=exit_))
    await cb.answer()


async def _issue(cb: CallbackQuery, db: Db, link: Link, d: Device, action: str, taken: dialog.Press) -> None:
    """Выдача одного устройства. Отказ чтения конфига — наружу, до того как нажатое ушло."""
    if not d.keyed:
        await show.edit(cb, db, words.unmanaged(_title(d)), kb.unmanaged_device_dialog(int(d.id)))
        await cb.answer()
        return
    target = cb.message
    if not isinstance(target, Message):
        raise RuntimeError("callback query without an accessible message")
    cfg = await link.of(configs_api.Api, "configs").of_device(int(d.id))
    # с запроса удаления Telegram мог нажатое уже убрать: повтор по срыву дальше прислал бы ключ второй раз
    taken.seal()
    if not await issue.vacate(cb, db):
        await cb.answer(chat_words.STALE_MENU)
        return
    await issue.send(target, db, cfg, _title(d), issue_kb.kind(action), finisher=issue_kb.finisher())
    await cb.answer()


async def on_menu(cb: CallbackQuery, callback_data: Menu, state: FSMContext, db: Db, link: Link, who: Who,
                  **data: Any) -> None:
    """Ряд выдачи главной — своим устройствам."""
    try:
        async with dialog.pressing(state, show.origin(cb)[2]) as taken:
            devices = await _issuable(link, who)
            if not devices:
                await cb.answer(Toast.add_device_first, show_alert=True)
                return
            if len(devices) == 1:
                await _issue(cb, db, link, devices[0], callback_data.action, taken)
                return
            await _pick(cb, db, link, who, devices, callback_data.action, ui.to_menu(Menu(action="main")))
    except dialog.Taken:
        await cb.answer(chat_words.STALE_MENU)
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


async def on_device(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, db: Db, link: Link,
                    **data: Any) -> None:
    """Выдача одного устройства — из выбора, карточки, уведомления."""
    try:
        async with dialog.pressing(state, show.origin(cb)[2]) as taken:
            d = await common.device(link, callback_data.device_id)
            await _issue(cb, db, link, d, callback_data.action, taken)
    except dialog.Taken:
        await cb.answer(chat_words.STALE_MENU)
    except RemoteError as e:
        await errors.refused(cb, e, REFUSED)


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


__all__ = ["REFUSED", "make_router", "on_device", "on_gen_for", "on_menu", "on_self"]
