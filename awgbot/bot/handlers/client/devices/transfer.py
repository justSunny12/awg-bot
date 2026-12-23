"""transfer.py — «👤 Передать другу» своего устройства (подтверждение и выпуск кода передачи) и «🔁 Приглашение» —
новый код для устройства, чей код ещё не предъявлен. Итог обоих — приглашение другу и завершитель новыми сообщениями,
нажатое уходит.

Передача — добавочное действие, под диалогом (метка — вид и номер устройства): кнопка прежнего сообщения и двойное
нажатие не исполняются. Исход неизвестен (ответа нет в срок) — карточка, прочитанная заново, с этой строкой: код мог
выйти, и на карточке тогда «🔁 Приглашение». Передать можно своё с ключом сервера, ещё не переданное: иначе — слова
«устройства нет», как у кнопки прежней карточки. Новый код — по кнопке сообщения, взятой до вызова агента: второе
нажатие не выпускает второй код, погасив первый.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Closure
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_DEVICE, NO_HANDOVER, Device, Parties
from awgbot.agent.identity.model import Issued
from awgbot.bot import dialog, errors, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import DeviceCB
from awgbot.bot.devices import issue, read
from awgbot.bot.handlers.client.devices import card, common
from awgbot.bot.keyboards.devices import transfer as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import chat
from awgbot.render.clock import Clock
from awgbot.render.devices import terms
from awgbot.render.devices import transfer as words

KIND: Final = "dev_transfer"        # вид диалога подтверждения
TITLE: Final = "title"              # имя передаваемого — приглашению


async def on_ask(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                 **_: Any) -> None:
    """Подтверждение на месте карточки."""
    n = callback_data.device_id
    try:
        got = await common.sides(link, n, link.of(blocks_api.Api, "blocks").device.call(n))
    except RemoteError as e:
        await read.refused(cb, e, common.GONE)
        return
    d: Device = got[0]
    parties: Parties = got[1]
    if common.whose(who, d, parties) != "own" or not d.keyed or d.handover:
        await errors.tell(cb, common.GONE[NO_DEVICE])
        return
    closure: Closure = got[2]
    if "admin_notified" in closure.reasons:
        await errors.tell(cb, terms.UNSENT_BLOCKED)
        return
    await state.clear()
    await dialog.opened(state, KIND, n)
    await state.update_data({TITLE: issue.title(d)})
    await show.edit(cb, db, words.ask(issue.title(d), blocked=common.OWN_BLOCK in closure.reasons), kb.ask_kb(n))
    await cb.answer()


async def _out(cb: CallbackQuery, db: Db, port: Any, name: str, issued: Issued) -> None:
    """Нажатое прочь, приглашение и завершитель новыми сообщениями."""
    pressed = cb.message
    await show.drop_message(cb, db)
    if isinstance(pressed, Message):
        await common.invite(pressed, db, port, name, issued)
    await cb.answer()


async def on_yes(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                 clock: Clock, port: Any = None, **data: Any) -> None:
    """«👤 Передать» из открытого подтверждения: код передачи и приглашение."""
    n = callback_data.device_id
    try:
        async with dialog.acting(state, KIND, n) as opened:
            issued: Issued = await link.of(devices_api.Api, "devices").handover(n)
    except RemoteError as e:
        unsure = errors.unsure(e)
        if unsure is None:
            await read.refused(cb, e, common.UNSENT)
            return
        errors.note(e, unsure)
        await state.clear()
        await outcome.done_here(cb, db, lambda: card.parts(link, clock, who, n), data, note=errors.line(unsure),
                                state=state, who=who, link=link, clock=clock)
        return
    await state.clear()
    await _out(cb, db, port, str(opened.get(TITLE) or ""), issued)


async def on_reinvite(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, link: Link, db: Db,
                      clock: Clock, port: Any = None, **data: Any) -> None:
    """«🔁 Приглашение»: новый код, прежний погашен агентом; друг успел принять прежний — свежая карточка и почему."""
    n = callback_data.device_id
    try:
        async with dialog.pressing(state, show.origin(cb)[2]) as taken:
            d = await read.device(link, n)
            issued: Issued = await link.of(devices_api.Api, "devices").handover_regenerate(n)
            taken.seal()
    except dialog.Taken:
        await cb.answer(chat.STALE_MENU)
        return
    except RemoteError as e:
        if errors.why(e) == NO_HANDOVER:
            await outcome.done_here(cb, db, lambda: card.parts(link, clock, who, n), data, toast=words.CLAIMED, alert=True,
                                    trace=words.CLAIMED, state=state, who=who, link=link, clock=clock)
            return
        await read.refused(cb, e, common.UNSENT)
        return
    await _out(cb, db, port, issue.title(d), issued)


def make_router() -> Router:
    router = Router(name="client.devices.transfer")
    router.callback_query(DeviceCB.filter(F.action == "transfer"))(on_ask)
    router.callback_query(DeviceCB.filter(F.action == "transfer_yes"))(on_yes)
    router.callback_query(DeviceCB.filter(F.action == "reinvite"))(on_reinvite)
    return router


__all__ = ["make_router"]
