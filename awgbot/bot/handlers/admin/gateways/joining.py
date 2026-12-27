"""joining.py — нажатия на сообщении подключения шлюза: ввести код, отменить подключение, отменить замену, прежнее
устройство после замены.

Кнопка — своей заявки: заявки нет, её сменила новая команда или код уже принят — «подключение больше не действует»
всплывашкой, сообщение не трогается. Ввод кода и вопрос об отмене замены — слоем на самом сообщении подключения, а не в
меню: меню выше — список шлюзов, им можно пользоваться. Присланный код уходит из чата сразу; формат, который договор не
примет, агенту не уходит. Не тот код, отказ после кода, «шлюз ещё без кода» — ввод жив, причина над приглашением;
верный код, конец попыток и срок — ввод закрыт, сообщение — итог (его же скажет строка хода). Второе сообщение, пришедшее,
пока первое ждёт агента, попытки не тратит: диалог уже взят.

Отмена нового шлюза — сразу; замены — вопросом: она возвращает линк прежнему устройству. «Отмена» вопроса и ввода
возвращает сообщение с командой, прочитанной заново. Исход неизвестен — «не вышло» не говорится.

Прежнее устройство после замены — вопрос под итогом, он же и подтверждение: «🗑 Удалить» снимает устройство, «Оставить»
убирает кнопки. Устройства уже нет — кнопки убираются; оно снова шлюз, у друга, у другого профиля или под его номером
уже другое имя (переименовано, база из чужой копии) — вопрос устарел: удаляют его из карточки.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import GATEWAY
from awgbot.agent.slots.model import NO_SLOT, Join, JoinVerdict
from awgbot.bot import dialog, errors, show, tidy
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwFormerCB, GwJoinCB
from awgbot.bot.devices import read
from awgbot.bot.gateways import joining, present
from awgbot.bot.keyboards.gateways import joining as kb
from awgbot.bot.states import GatewayJoinCode
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.gateway.server import revert_why
from awgbot.render.gateways import joining as words
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import toast_cap

CODE_KIND: Final = "gateway_join_code"     # диалог ввода кода; объект — слот
ASK_KIND: Final = "gateway_join_cancel"    # вопрос об отмене замены
SLOT, JID, MID = "gwjoin_slot", "gwjoin_id", "gwjoin_mid"
CODE_MAX: Final = 16                       # длиннее код не бывает: договор такой не примет


def _mid(cb: CallbackQuery) -> int:
    return show.origin(cb)[2]


async def _gone(cb: CallbackQuery, said: str = words.GONE) -> None:
    await cb.answer(toast_cap(said), show_alert=True)


async def _mine(link: Link, slot: int, jid: str) -> Join | None:
    """Открытая заявка кнопки: код ещё не принят; иначе — `None`."""
    join = await joining.slots(link).join(slot)
    return join if join is not None and join.id == jid and join.state in joining.OPEN else None


async def _layered(link: Link, join: Join, clock: Clock, *layer: str) -> str | None:
    """Сообщение со слоем — без команды; без слоя — с командой и кнопками, а команды больше нет — `None`."""
    line = joining.step(join, clock.tz, clock.now)
    if layer:
        return rich.layered(joining.brief(join, line), *layer)
    said = await joining.command(link, int(join.slot), join.id)
    return None if said is None else joining.drawn(join, said, line)


async def on_code(cb: CallbackQuery, callback_data: GwJoinCB, state: FSMContext, link: Link, clock: Clock, db: Db,
                  **data: Any) -> None:
    slot, jid = callback_data.slot, callback_data.jid
    join = await _mine(link, slot, jid)
    if join is None:
        await _gone(cb)
        return
    if join.state == "waiting":
        await _gone(cb, words.EARLY)
        return
    text = await _layered(link, join, clock, *words.prompt(), kb.typing(slot, jid))
    if text is None:
        await _gone(cb)
        return
    await show.close_input(cb.bot, db, show.origin(cb)[1], state,
                           dict(data, link=link, clock=clock))                  # ввод в меню закрыт — и вид его тоже
    await state.set_state(GatewayJoinCode.value)
    await dialog.opened(state, CODE_KIND, slot)
    await state.update_data({SLOT: slot, JID: jid, MID: _mid(cb)})
    await joining.put(cb.bot, show.origin(cb)[1].chat, _mid(cb), text)
    await cb.answer()


def _refusal(e: RemoteError) -> str | None:
    """Отказ после кода словами: код можно прислать снова; кода в таблице нет — `None`."""
    why = errors.why(e)
    if why == "device":
        return words.DEVICE.get(str(e.data.get("device") or ""), words.DEVICE["busy"])
    if why == "address_busy":
        return words.ADDRESS_BUSY
    if e.name == "busy" and e.data.get("why") == "restart":
        return words.RESTART
    kind = errors.kind_of(e)
    return errors.said(kind) if kind in ("host", "host_busy", "agent") else None


async def _over(message: Message, link: Link, clock: Clock, join: Join, mid: int, said: str) -> None:
    """Ввод жив: причина над приглашением."""
    text = await _layered(link, join, clock, words.warned(said), *words.prompt(), kb.typing(int(join.slot), join.id))
    if text is not None:
        await joining.put(message.bot, message.chat.id, mid, text)


async def _end(message: Message, state: FSMContext, mid: int, text: str) -> None:
    await state.clear()
    await joining.put(message.bot, message.chat.id, mid, text)


async def _unknown(link: Link, join: Join, clock: Clock, said: str) -> str:
    """Исход кода неизвестен: заявка перечитана, и команда с кнопками остаётся на сообщении — ввести код или отменить
    больше негде. Не перечиталась — кнопки без команды; заявки уже нет или код принят — одна строка: итог скажет ход."""
    slot = int(join.slot)
    try:
        now = await _mine(link, slot, join.id)
        text = None if now is None else await _layered(link, now, clock)
        return rich.para(said) if text is None else rich.para(said) + text
    except RemoteError as e:
        errors.note(e, errors.kind_of(e))
        return joining.brief(join, said) + kb.main(slot, join.id, joining.replacing(join))


def _closed(verdict: JoinVerdict, join: Join) -> str:
    """Итог закрытого кодом: верный — «подключаю»; попытки кончились, срок — словами по виду заявки."""
    name, slot = join.name, int(join.slot)
    if verdict.result == "ok":
        return words.accepted(name, slot)
    close = "code" if verdict.result == "refused" else "expired"
    return joining.ended(close, name, slot if joining.replacing(join) else 0)


async def on_typed(message: Message, state: FSMContext, db: Db, link: Link, clock: Clock, **data: Any) -> None:
    memo = await state.get_data()
    slot, jid, mid = int(memo.get(SLOT) or 0), str(memo.get(JID) or ""), int(memo.get(MID) or 0)
    if message.bot is not None:
        await tidy.delete_many(message.bot, message.chat.id, [message.message_id])
    taken = await dialog.take(state, CODE_KIND, slot)
    if taken is None:
        return                                             # первое сообщение ещё ждёт агента: второе мимо
    typed = "".join((message.text or "").split())
    join: Join | None = None
    try:
        join = await _mine(link, slot, jid)
        if join is None:
            await _end(message, state, mid, words.warned(words.GONE))
            return
        if not 0 < len(typed) <= CODE_MAX:
            await dialog.reopen(state, taken, CODE_KIND, slot)
            await _over(message, link, clock, join, mid, words.FORMAT)
            return
        verdict = await joining.slots(link).join_code(slot, jid, typed)
    except RemoteError as e:
        unsure = errors.unsure(e)
        said = None if unsure is not None else _refusal(e)
        if unsure is not None and join is not None:
            errors.note(e, unsure)
            await _end(message, state, mid, await _unknown(link, join, clock, errors.line(unsure)))
            return
        if said is None or join is None:                   # заявка не прочитана: о коде агент ещё не слышал
            await dialog.reopen(state, taken, CODE_KIND, slot)
            raise
        await dialog.reopen(state, taken, CODE_KIND, slot)
        await _over(message, link, clock, join, mid, said)
        return
    if verdict.result == "ok":
        await present.changed(link, db, data)
    await _verdict(message, state, taken, link, clock, verdict, join, mid)


async def _verdict(message: Message, state: FSMContext, taken: dict[str, Any], link: Link, clock: Clock,
                   verdict: JoinVerdict, join: Join, mid: int) -> None:
    slot = int(join.slot)
    if verdict.result in ("ok", "refused", "expired"):
        await _end(message, state, mid, _closed(verdict, verdict.join or join))
        return
    if verdict.result == "gone":
        await _end(message, state, mid, words.warned(words.GONE))
        return
    said = {"format": words.FORMAT, "wrong": words.wrong(verdict.left), "wait": words.EARLY}[verdict.result]
    await dialog.reopen(state, taken, CODE_KIND, slot)
    await _over(message, link, clock, verdict.join or join, mid, said)


async def on_cancel(cb: CallbackQuery, callback_data: GwJoinCB, state: FSMContext, link: Link, clock: Clock, db: Db,
                    **data: Any) -> None:
    slot, jid = callback_data.slot, callback_data.jid
    join = await _mine(link, slot, jid)
    if join is None:
        await _gone(cb)
        return
    if not joining.replacing(join):
        await _cancel(cb, link, join)
        return
    text = await _layered(link, join, clock, *words.ask_cancel(join.name), kb.asking(slot, jid))
    if text is None:
        await _gone(cb)
        return
    await show.close_input(cb.bot, db, show.origin(cb)[1], state, dict(data, link=link, clock=clock))
    await dialog.opened(state, ASK_KIND, slot)
    await state.update_data({SLOT: slot, JID: jid})
    await joining.put(cb.bot, show.origin(cb)[1].chat, _mid(cb), text)
    await cb.answer()


async def on_cancel_yes(cb: CallbackQuery, callback_data: GwJoinCB, state: FSMContext, link: Link, **_: Any) -> None:
    slot = callback_data.slot
    taken = await dialog.claim(state, ASK_KIND, slot)
    try:
        join = await _mine(link, slot, callback_data.jid)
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
    """«Отмена» вопроса или ввода: диалог этого слота закрыт, сообщение — с командой снова."""
    slot = callback_data.slot
    for kind in (CODE_KIND, ASK_KIND):
        if await dialog.take(state, kind, slot) is not None:
            await state.clear()
    join = await _mine(link, slot, callback_data.jid)
    text = None if join is None else await _layered(link, join, clock)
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
    router.callback_query(GwJoinCB.filter(F.action == kb.CODE))(on_code)
    router.callback_query(GwJoinCB.filter(F.action == kb.CANCEL))(on_cancel)
    router.callback_query(GwJoinCB.filter(F.action == kb.CANCEL_YES))(on_cancel_yes)
    router.callback_query(GwJoinCB.filter(F.action == kb.BACK))(on_back)
    router.callback_query(GwFormerCB.filter(F.action.in_({kb.DROP, kb.KEEP})))(on_former)
    router.message(GatewayJoinCode.value)(on_typed)
    return router


__all__ = ["make_router"]
