"""setup.py — «📶 Настраиваем устройство» и выдача из него, за ней — «📶 Подключаемся».

Выбор устройства: шаг — новым сообщением, список за ним уходит (кнопки списка не висят над ключом), ключ, из-под
которого открыли гайд, остаётся. Номер устройства — из
кнопки: устройства уже нет или оно не того, кто смотрит, — «не найдено», сообщение на месте. «⬅️ Назад» с
«Подключаемся» — тот же шаг на месте.

Выдача — общая у ролей (`devices/issue.one`) без выхода: отказ до ухода нажатого — всплывашка, шаг на месте; удалось —
шаг ушёл, ключ в чате служебным, «📶 Подключаемся» — новым живым меню под ним. Шаги гайда — один экран: ключ живёт,
пока человек из гайда не вышел (`same` у показа), дальше — как всё выданное. Двойное нажатие выдаёт один раз.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.devices.model import Device
from awgbot.bot import errors, issue as issue_send, media, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import DeviceCB, GuideCB
from awgbot.bot.devices import issue, read
from awgbot.bot.handlers.guide import common
from awgbot.bot.keyboards.guide import route
from awgbot.bot.keyboards.guide.connected import connected_kb
from awgbot.bot.keyboards.guide.setup import setup_kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.guide import connected as connected_words
from awgbot.render.guide import setup as words


def parts(d: Device, variant: str, *, guest: bool) -> screens.Parts:
    return words.text(issue.title(d)), setup_kb(int(d.id), variant, guest=guest)


async def _device(cb: CallbackQuery, link: Link, who: Who, n: int, held: bool) -> Device | None:
    """Устройство из кнопки; нет его или оно не смотрящего — всплывашка и `None`."""
    try:
        d = await read.device(link, n)
    except RemoteError as e:
        await read.refused(cb, e)
        return None
    if not common.mine(d, who, held):
        await errors.tell(cb, common.NOT_FOUND)
        return None
    return d


async def on_device(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                    role: str = "", **_: Any) -> None:
    held = common.guest(role)
    d = await _device(cb, link, who, callback_data.device_id, held)
    if d is None:
        return
    await state.clear()
    bot, place, mid = show.origin(cb)
    # шаг — раньше удаления списка: сорвалась отправка — человек остаётся со списком
    await show.send_menu_to(bot, db, place, *parts(d, route.CONNECT, guest=held), keep=mid, same=True)
    await show.drop(bot, db, place.chat, mid)
    await cb.answer()


async def on_back(cb: CallbackQuery, callback_data: GuideCB, state: FSMContext, who: Who, db: Db, link: Link,
                  role: str = "", **_: Any) -> None:
    held = common.guest(role)
    d = await _device(cb, link, who, callback_data.dev, held)
    if d is None:
        return
    await state.clear()
    await media.screen(cb, db, *parts(d, callback_data.guide, guest=held), same=True)
    await cb.answer()


async def on_issue(cb: CallbackQuery, callback_data: GuideCB, state: FSMContext, who: Who, db: Db, link: Link,
                   role: str = "", **_: Any) -> None:
    held = common.guest(role)
    d = await issue.one(cb, db, state, link, callback_data.dev, f"gen_{callback_data.kind}", common.way(who, held))
    if d is None:
        return
    bot, place, _mid = show.origin(cb)
    await show.send_menu_to(bot, db, place, connected_words.TEXT,
                            connected_kb(int(d.id), callback_data.guide, guest=held))


def make_router() -> Router:
    router = Router(name="guide.setup")
    router.callback_query(DeviceCB.filter(F.action == route.PICK))(on_device)
    router.callback_query(GuideCB.filter(F.guide.in_(route.VARIANTS) & (F.step == 1) & (F.kind == "")
                                         & (F.dev > 0)))(on_back)
    router.callback_query(GuideCB.filter(F.guide.in_(route.VARIANTS) & F.kind.in_(issue_send.KINDS)
                                         & (F.dev > 0)))(on_issue)
    return router


__all__ = ["make_router", "parts"]
