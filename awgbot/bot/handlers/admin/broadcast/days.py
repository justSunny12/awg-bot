"""days.py — на сколько дней продлить: пресетом или своим числом («✏️ Другое»).

Дни здесь только запоминаются; начисление — одно действие при отправке. Своё число — от 1 до `DAYS_MAX`: дальше —
опечатка, а не намерение. Число принимается и под пресетами: вопрос один и тот же.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot import dialog, show
from awgbot.bot.broadcast import memo, wizard
from awgbot.bot.callbacks import PresetCB
from awgbot.bot.inputs import parse_uint
from awgbot.bot.keyboards.broadcast import days as kb
from awgbot.bot.states import Broadcast
from awgbot.bot.store import Db
from awgbot.render.broadcast import days as words


async def on_preset(cb: CallbackQuery, callback_data: PresetCB, state: FSMContext, db: Db, **data: Any) -> None:
    got = await dialog.alive(state, memo.KIND)
    if callback_data.val == kb.OTHER:
        await show.edit(cb, db, wizard.number_step(got))
        await cb.answer()
        return
    if not 1 <= int(callback_data.val) <= memo.DAYS_MAX:
        raise SkipHandler()
    await state.update_data({memo.DAYS: int(callback_data.val)})
    await wizard.onward(cb, state, db, data)
    await cb.answer()


async def on_typed(message: Message, state: FSMContext, db: Db, **data: Any) -> None:
    """Своё число дней: не в пределах — тот же ввод с причиной."""
    got = await dialog.alive(state, memo.KIND)
    await show.keep_input(db, message)
    n = parse_uint(message.text, 1, memo.DAYS_MAX)
    if n is None:
        await show.show_parts(message, db, wizard.number_step(got, words.bad(memo.DAYS_MAX)), None)
        await wizard.swept(message, db, state)
        return
    await state.update_data({memo.DAYS: n})
    await state.set_state(Broadcast.text)
    await wizard.swept(message, db, state)
    await wizard.forward(message, state, db, data)


def make_router() -> Router:
    router = Router(name="admin.broadcast.days")
    router.callback_query(PresetCB.filter(F.kind == kb.KIND), Broadcast.days)(on_preset)
    router.message(Broadcast.days)(on_typed)
    return router


__all__ = ["make_router"]
