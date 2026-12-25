"""transfer.py — «🔀 Передать» своего устройства (вопрос и выпуск кода передачи) и «новое» у приглашения —
новый код для устройства, чей код ещё не предъявлен. Карточка остаётся на месте — со строкой «⏳ Приглашение другу», —
приглашение и пояснение под ним приходят ниже (`common.invite`).

Передача — добавочное действие, под диалогом (метка — вид и номер устройства): кнопка прежнего сообщения и двойное
нажатие не исполняются. Исход неизвестен (ответа нет в срок) — карточка, прочитанная заново, с этим отказом: код мог
выйти, и на карточке тогда «⏳ Приглашение другу». Передать можно своё с ключом сервера, ещё не переданное: иначе — слова
«устройства нет», как у кнопки прежней карточки. Новый код — по кнопке сообщения, взятой, пока приглашение не ушло:
второе нажатие за это время не выпускает второй код; позже — выпускает, и погашенное им приглашение из чата уходит.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_DEVICE, NO_HANDOVER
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
                 clock: Clock, **data: Any) -> None:
    """Вопрос слоем над карточкой."""
    n = callback_data.device_id
    try:
        s = await common.seen(link, who, n)
    except RemoteError as e:
        await read.refused(cb, e, common.GONE)
        return
    d, reasons = s.device, s.closure.reasons
    if s.whose != "own" or not d.keyed or d.handover:
        await errors.tell(cb, common.GONE[NO_DEVICE])
        return
    if "admin_notified" in reasons:
        await errors.tell(cb, terms.UNSENT_BLOCKED)
        return
    await state.clear()
    await dialog.opened(state, KIND, n)
    await state.update_data({TITLE: issue.title(d)})
    await show.over(cb, db, common.CARD, n, (words.ask(issue.title(d), blocked=common.OWN_BLOCK in reasons),
                                             kb.answers(n, common.cancel(n))), data, host=await card.parts(link, clock, who, n, s))
    await cb.answer()


async def on_yes(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, db: Db, link: Link,
                 clock: Clock, port: Any = None, **data: Any) -> None:
    """«🔀 Передать» из открытого подтверждения: код передачи и приглашение."""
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
        await outcome.done_here(cb, db, lambda: card.parts(link, clock, who, n), data, fail=errors.said(unsure),
                                state=state, who=who, link=link, clock=clock)
        return
    await state.clear()
    await outcome.done_here(cb, db, lambda: card.parts(link, clock, who, n), data, mark=terms.INVITED, state=state,
                            who=who, link=link, clock=clock)
    if isinstance(cb.message, Message):
        await common.invite(cb.message, db, port, str(opened.get(TITLE) or ""), issued)


async def on_reinvite(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext, who: Who, link: Link, db: Db,
                      clock: Clock, port: Any = None, **data: Any) -> None:
    """«новое»: новый код, прежний погашен агентом; друг успел принять прежний — свежая карточка и почему."""
    n = callback_data.device_id
    try:
        async with dialog.pressing(state, show.origin(cb)[2]):
            d = await read.device(link, n)
            issued: Issued = await link.of(devices_api.Api, "devices").handover_regenerate(n)
            if isinstance(cb.message, Message):
                await common.invite(cb.message, db, port, issue.title(d), issued)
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
    await cb.answer()


def make_router() -> Router:
    router = Router(name="client.devices.transfer")
    router.callback_query(DeviceCB.filter(F.action == "transfer"))(on_ask)
    router.callback_query(DeviceCB.filter(F.action == "transfer_yes"))(on_yes)
    router.callback_query(DeviceCB.filter(F.action == "reinvite"))(on_reinvite)
    return router


__all__ = ["make_router"]
