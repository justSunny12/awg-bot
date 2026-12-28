"""block.py — ручная блокировка устройства администратором и её снятие, слоями над карточкой.

Вопрос — с тумблером «уведомить», когда есть кого: у своего и у устройства без владельца его нет. Состояние тумблера — в
данных кнопок: нажатие приходит сюда же с новым. Одна ручная причина снимается сразу с карточки: это перезапись, второе
касание, пока идёт первое, молчит (взятие нажатого сообщения); несколько — выбор, какую снять, или «🔓 Снять все»; сняли не
все — устройство остаётся закрытым, и всплывашка говорит об этом.

Вопрос и выбор — диалог (`bot/dialog.py`): действуют, только пока открыты, берутся до вызова агента, отказ возвращает их.
Уведомление второй стороне выпускает агент (тихая блокировка — молча).
"""
from __future__ import annotations

from html import escape
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.bot import dialog, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import BlockCB
from awgbot.bot.devices import card, read
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.keyboards import blocks as blocks_kb
from awgbot.bot.keyboards.devices.terms import cancel
from awgbot.bot.middleware import arrows_of, gateways_of
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.devices import block as words
from awgbot.render.devices.terms import manual

SILENT: Final = "silent"            # вид в данных кнопки: без уведомления
BLOCK: Final = "adm_dev_block"      # вид диалога вопроса блокировки
UNBLOCK: Final = "adm_dev_unblock"  # вид диалога выбора причины
STANDS: Final = "stands"            # сколько ручных причин стояло, когда выбор открыли


async def _done(cb: CallbackQuery, db: Db, state: FSMContext, n: int, said: str, data: dict[str, Any], **ctx: Any) -> None:
    await outcome.done_here(cb, db, (common.CARD, n), data, toast=said, trace=escape(said, quote=False), state=state, **ctx)


async def on_menu_block(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, who: Who, db: Db, link: Link,
                        clock: Clock, **data: Any) -> None:
    """Вопрос; нажатие тумблера — он же с новым состоянием."""
    s = await card.pressed(cb, link, who, callback_data.ref)
    if s is None:
        return
    notify = callback_data.kind != SILENT if s.whose == "profile" else None
    await state.clear()
    await dialog.opened(state, BLOCK, s.id)
    await show.over(cb, db, common.CARD, s.id, (words.admin_ask(s.name), blocks_kb.block_rows(
        common.DEVICE, s.id, cancel(s.id), pause=None, notify=notify)), data, card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
    await cb.answer()


async def on_block(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, who: Who, db: Db, link: Link,
                   clock: Clock, **data: Any) -> None:
    n, silent = callback_data.ref, callback_data.kind == SILENT
    try:
        async with dialog.acting(state, BLOCK, n):
            await link.of(blocks_api.Api, "blocks").device_block(n, "admin_silent" if silent else "admin_notified")
    except RemoteError as e:
        await read.refused(cb, e, common.REFUSED)
        return
    await state.clear()
    await _done(cb, db, state, n, words.blocked(silent=silent), data, who=who, link=link, clock=clock)


async def on_menu_unblock(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, who: Who, db: Db,
                          link: Link, clock: Clock, **data: Any) -> None:
    """«🔓 Разблокировать»: одна ручная причина — снимается сразу; несколько — выбор; ни одной (сняли, пока карточка
    висела) — свежая карточка."""
    try:
        async with dialog.pressing(state, show.origin(cb)[2]):
            s = await card.pressed(cb, link, who, callback_data.ref)
            if s is None:
                return
            stands = manual(frozenset(s.closure.reasons))
            if len(stands) > 1:
                await state.clear()
                await dialog.opened(state, UNBLOCK, s.id)
                await state.update_data({STANDS: len(stands)})
                await show.over(cb, db, common.CARD, s.id, (words.UNBLOCK_ASK, blocks_kb.unblock_rows(
                    common.DEVICE, s.id, stands, cancel(s.id))), data, card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
                await cb.answer()
                return
            if stands:
                await link.of(blocks_api.Api, "blocks").device_unblock(s.id, stands)
            said = words.unblocked(s.name, str(s.parties.owner.name) if s.whose == "profile" else "") if stands else ""
            await _done(cb, db, state, s.id, said, data, who=who, link=link, clock=clock)
    except dialog.Taken:
        await cb.answer()
    except RemoteError as e:
        await read.refused(cb, e, common.REFUSED)


async def on_unblock(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, who: Who, db: Db, link: Link,
                     clock: Clock, **data: Any) -> None:
    """Выбранная причина или «🔓 Снять все» — одним действием."""
    n, kind = callback_data.ref, callback_data.kind
    reasons = [r for r in common.MANUAL if kind in (blocks_kb.EVERY, blocks_kb.kind_of(r))]
    try:
        async with dialog.acting(state, UNBLOCK, n) as opened:
            await link.of(blocks_api.Api, "blocks").device_unblock(n, reasons)
    except RemoteError as e:
        await read.refused(cb, e, common.REFUSED)
        return
    await state.clear()
    said = words.lifted(reasons[0], int(opened.get(STANDS) or 2) - 1) if len(reasons) == 1 else words.UNBLOCKED
    await _done(cb, db, state, n, said, data, who=who, link=link, clock=clock)


def make_router() -> Router:
    router = Router(name="admin.devices.block")
    dev = F.target == common.DEVICE
    router.callback_query(BlockCB.filter(dev & (F.action == "menu_block")))(on_menu_block)
    router.callback_query(BlockCB.filter(dev & (F.action == "block") & F.kind.in_((SILENT, "notified"))))(on_block)
    router.callback_query(BlockCB.filter(dev & (F.action == "menu_unblock")))(on_menu_unblock)
    router.callback_query(BlockCB.filter(dev & (F.action == "unblock") & F.kind.in_((SILENT, "notified", "user", "all"))))(
        on_unblock)
    return router


__all__ = ["make_router"]
