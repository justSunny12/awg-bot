"""entry.py — ввод значения шлюза слоем: общий обработчик всех полей, которые объявили экраны (`bot/gateways/entry.py`).

Как ввод спрашивает, принимает и чем кончается — `bot/typed.py`, одно правило с настройками. Здесь своё: поле — у слота, и
шлюз могли снять, пока вводили, — тогда вместо экрана список шлюзов.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot import typed
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.gateways import entry
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.states import GatewayInput
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock


async def on_open(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    e, slot = entry.of(callback_data.action), callback_data.slot
    ctx: dict[str, Any] = dict(data, link=link)
    try:
        prompt = e.ask(await e.seen(link, slot))
    except RemoteError as refused:
        await common.lost(cb, db, refused, state, ctx)
        return
    await typed.ask(cb, db, state, GatewayInput.value, e, e.name, (e.kind, slot), prompt, ctx, door=kb.at(e.back, slot).pack())


async def on_input(message: Message, state: FSMContext, db: Db, link: Link, clock: Clock, **data: Any) -> None:
    memo = await typed.held(state)
    ctx: dict[str, Any] = dict(data, link=link, clock=clock)

    async def lost(e: RemoteError) -> bool:
        if not common.gone(e):
            return False
        await common.lost_typed(message, db, state, ctx)
        return True
    e, slot = entry.of(memo[typed.FIELD]), int(memo["ctx_ref"])
    step = e.then

    async def then(got: Any) -> None:
        assert step is not None
        try:
            await step(message, dict(ctx, state=state, db=db), slot, got)
        except RemoteError as refused:
            if not await lost(refused):
                raise
    await typed.accept(message, db, state, e, memo, ctx, lost=lost, then=then if step is not None else None)


def make_router() -> Router:
    router = Router(name="admin.gateways.entry")
    router.callback_query(GwSlotCB.filter(F.action.in_(entry.known())))(on_open)
    router.message(GatewayInput.value)(on_input)
    return router


__all__ = ["make_router"]
