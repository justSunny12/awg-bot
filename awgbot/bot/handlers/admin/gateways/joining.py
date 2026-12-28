"""joining.py — нажатия на сообщении подключения шлюза: отменить подключение, отменить замену, прежнее устройство после
замены. Код с экрана шлюза присылают без нажатия (`joincode.py`).

Кнопка — своей заявки: заявки нет, её сменила новая команда или код уже принят — «подключение больше не действует»
всплывашкой, сообщение не трогается. Вопрос об отмене замены — слоем на самом сообщении подключения, а не в меню: меню
выше — список шлюзов, им можно пользоваться.

Отмена нового шлюза — сразу; замены — вопросом: она возвращает линк прежнему устройству. «Отмена» вопроса возвращает
сообщение, каким его рисует заявка: шлюза ещё нет — с командой, прочитанной заново, подключился — с приглашением кода.
Исход неизвестен — «не вышло» не говорится.

Прежнее устройство после замены — вопрос под итогом, он же и подтверждение: «🗑 Удалить» снимает устройство, «Оставить»
убирает кнопки. Устройства уже нет — кнопки убираются; оно снова шлюз, у друга, у другого профиля или под его номером
уже другое имя (переименовано, база из чужой копии) — вопрос устарел: удаляют его из карточки.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import GATEWAY
from awgbot.agent.slots.model import NO_SLOT, Join
from awgbot.bot import dialog, errors, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwFormerCB, GwJoinCB
from awgbot.bot.devices import read
from awgbot.bot.gateways import joining
from awgbot.bot.keyboards.gateways import joining as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.gateway.server import revert_why
from awgbot.render.gateways import joining as words
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import toast_cap

ASK_KIND: Final = "gateway_join_cancel"    # вопрос об отмене замены; объект — слот


def _mid(cb: CallbackQuery) -> int:
    return show.origin(cb)[2]


async def _gone(cb: CallbackQuery, said: str = words.GONE) -> None:
    await cb.answer(toast_cap(said), show_alert=True)


async def on_cancel(cb: CallbackQuery, callback_data: GwJoinCB, state: FSMContext, link: Link, clock: Clock, db: Db,
                    **data: Any) -> None:
    slot, jid = callback_data.slot, callback_data.jid
    join = await joining.mine(link, slot, jid)
    if join is None:
        await _gone(cb)
        return
    if not joining.replacing(join):
        await _cancel(cb, link, join)
        return
    text = rich.layered(joining.brief(join, joining.step(join, clock.tz, clock.now)), *words.ask_cancel(join.name),
                        kb.asking(slot, jid))
    await show.close_input(cb.bot, db, show.origin(cb)[1], state, dict(data, link=link, clock=clock))
    await dialog.opened(state, ASK_KIND, slot)
    await joining.put(cb.bot, show.origin(cb)[1].chat, _mid(cb), text)
    await cb.answer()


async def on_cancel_yes(cb: CallbackQuery, callback_data: GwJoinCB, state: FSMContext, link: Link, **_: Any) -> None:
    slot = callback_data.slot
    taken = await dialog.claim(state, ASK_KIND, slot)
    try:
        join = await joining.mine(link, slot, callback_data.jid)
        if join is None:
            await state.clear()
            await _gone(cb)
            return
        await _cancel(cb, link, join)
    except BaseException:
        await dialog.reopen(state, taken, ASK_KIND, slot)
        raise
    await state.clear()


async def _cancel(cb: CallbackQuery, link: Link, join: Join) -> None:
    slot, replace = int(join.slot), joining.replacing(join)
    try:
        closed = await joining.slots(link).join_cancel(slot, join.id)
    except RemoteError as e:
        unsure = errors.unsure(e)
        if unsure is not None:
            errors.note(e, unsure)
            await cb.answer(errors.toast(unsure), show_alert=True)
            return
        if errors.why(e) == "joined":
            await _gone(cb, words.JOINED)
            return
        raise
    if closed is None:
        await _gone(cb)
        return
    if closed.revert.ok:
        text = words.cancelled(join.name, slot if replace else 0)
    else:
        text = words.revert_failed(join.name, slot if replace else 0, revert_why(closed.revert.text, closed.revert.why))
    await joining.put(cb.bot, show.origin(cb)[1].chat, _mid(cb), text)
    await cb.answer()


async def on_back(cb: CallbackQuery, callback_data: GwJoinCB, state: FSMContext, link: Link, clock: Clock,
                  **_: Any) -> None:
    """«Отмена» вопроса: он закрыт, сообщение — снова по состоянию заявки."""
    slot = callback_data.slot
    if await dialog.take(state, ASK_KIND, slot) is not None:
        await state.clear()
    join = await joining.mine(link, slot, callback_data.jid)
    text = None if join is None else await joining.view(link, join, joining.step(join, clock.tz, clock.now))
    if text is None:
        await _gone(cb)
        return
    await joining.put(cb.bot, show.origin(cb)[1].chat, _mid(cb), text)
    await cb.answer()


async def _former(cb: CallbackQuery, link: Link, slot: int, said: str) -> None:
    """Итог подключения с ответом о прежнем устройстве — без кнопок; слота уже нет — один ответ."""
    try:
        said = words.done((await joining.slots(link).get(slot)).name, slot, "") + said
    except RemoteError as e:
        if errors.why(e) != NO_SLOT:
            errors.note(e, errors.kind_of(e))
    await joining.put(cb.bot, show.origin(cb)[1].chat, _mid(cb), said)


async def on_former(cb: CallbackQuery, callback_data: GwFormerCB, who: Who, db: Db, link: Link, **data: Any) -> None:
    n, slot = callback_data.device, callback_data.slot
    try:
        d = await read.device(link, n)
        if callback_data.action == kb.KEEP:
            await _former(cb, link, slot, words.former_kept(d.name, n))
            await cb.answer()
            return
        if kb.sign(d.name) != callback_data.sign or d.gateway or d.holder is not None or who.profile is None or int(d.profile) != int(who.profile):
            await _gone(cb, words.FORMER_TAKEN)
            return
        await link.of(devices_api.Api, "devices").remove(n)
    except RemoteError as e:
        if read.gone(e):
            await _former(cb, link, slot, words.FORMER_DROPPED)
            await _gone(cb, words.FORMER_GONE)
            return
        await read.refused(cb, e, {GATEWAY: words.FORMER_TAKEN})
        return
    await _former(cb, link, slot, words.FORMER_DROPPED)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.gateways.joining")
    router.callback_query(GwJoinCB.filter(F.action == kb.CANCEL))(on_cancel)
    router.callback_query(GwJoinCB.filter(F.action == kb.CANCEL_YES))(on_cancel_yes)
    router.callback_query(GwJoinCB.filter(F.action == kb.BACK))(on_back)
    router.callback_query(GwFormerCB.filter(F.action.in_({kb.DROP, kb.KEEP})))(on_former)
    return router


__all__ = ["make_router"]
