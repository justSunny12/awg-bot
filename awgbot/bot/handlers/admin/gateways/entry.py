"""entry.py — ввод значения шлюза слоем: общий обработчик всех полей, которые объявили экраны (`bot/gateways/entry.py`).

Приглашение помнит диалог, и переспрос показывает его без второго чтения. Введённое не годится или запись отказана
словами — ввод жив, причина над подсказкой; из списка принято не всё — принятое подсвечено на экране, не принятое названо,
хвост — дверью в список. Исход неизвестен — ввод закрыт: повтор добавил бы то, что, может быть, уже добавлено. Второе
сообщение, пришедшее вместе с первым, уходит мимо: диалог уже взят.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot import dialog, errors, links, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.gateways import entry
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.lists import snapshot
from awgbot.bot.place import Place
from awgbot.bot.settings import section
from awgbot.bot.states import GatewayInput
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.gateways import terms as words
from awgbot.render.textfmt import rich

VALUE: Final = "gateway_value"           # вид диалога ввода; объект — слот
FIELD: Final = "gateway_field"           # какое поле вводят
ASK: Final = "gateway_ask"               # блоки приглашения — переспросу


async def on_open(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    e, slot = entry.of(callback_data.action), callback_data.slot
    ctx: dict[str, Any] = dict(data, link=link)
    try:
        prompt = e.ask(await e.seen(link, slot))
    except RemoteError as refused:
        await common.lost(cb, db, refused, state, ctx)
        return
    await state.clear()
    await state.set_state(GatewayInput.value)
    await dialog.opened(state, VALUE, slot)
    await show.ask_over(cb, db, state, prompt, e.kind, slot, ctx, None, ctx_hide=e.hide, **{FIELD: e.name, ASK: prompt})
    await cb.answer()


async def _more(db: Db, port: Any, clock: Clock, place: Place, title: str, rows: tuple[str, ...], back: str) -> str:
    """Дверь в список всего не принятого, когда поимённо оно не помещается; список не записался — пусто."""
    key = await db.run(snapshot.keep_rows, links.bot_name(port), place.chat, title, rows, back, words.SHOWN, now=clock.now,
                       tz=clock.tz)
    return rich.go(key, words.rest(len(rows))) if key else ""


async def on_input(message: Message, state: FSMContext, db: Db, link: Link, clock: Clock, **data: Any) -> None:
    slot = int((await state.get_data()).get("ctx_ref") or 0)
    memo = await dialog.alive(state, VALUE, slot)
    e = entry.of(memo[FIELD])
    ctx: dict[str, Any] = dict(data, link=link, clock=clock)
    await show.keep_input(db, message)

    async def again(bad: section.Bad) -> None:
        blocks: tuple[str, ...] = () if isinstance(bad, section.Shut) else memo[ASK]
        marks: section.Marks = None
        if isinstance(bad, section.Partly):
            more = await _more(db, data.get("port"), clock, Place.of(message), bad.title, bad.rows, kb.at(e.back, slot).pack())
            blocks, marks = (words.rejected(bad.rows, more), *blocks), bad.marks
        await show.back_to_context(message, db, memo, fail=str(bad), again=blocks, mark=marks or "", state=state, **ctx)
    try:
        got = e.parse((message.text or "").strip())
    except section.Bad as bad:
        await again(bad)
        return
    try:
        async with dialog.acting(state, VALUE, slot):
            marks = await e.put(link, slot, got)
    except section.Bad as bad:
        await again(bad)
        return
    except RemoteError as refused:
        unsure = errors.unsure(refused)
        if unsure is not None:
            errors.note(refused, unsure)
            await again(section.Shut(errors.said(unsure)))
            return
        if common.gone(refused):
            await common.lost_typed(message, db, state, ctx)
            return
        said = section.refusal(refused, e.refused)
        if said is None:
            raise
        await again(section.Bad(said))
        return
    await state.clear()
    await show.back_to_context(message, db, memo, mark=marks or e.row, state=state, **ctx)


def make_router() -> Router:
    router = Router(name="admin.gateways.entry")
    router.callback_query(GwSlotCB.filter(F.action.in_(entry.known())))(on_open)
    router.message(GatewayInput.value)(on_input)
    return router


__all__ = ["make_router"]
