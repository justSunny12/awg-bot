"""block.py — ручная блокировка устройства администратором: экран с тумблером «уведомить», блокировка, снятие
одной ручной причины сразу с карточки, выбор причины, когда их несколько, и «✖️ Отмена».

Состояние тумблера живёт в данных кнопок, как у блокировки профиля (`keyboards/blocks`). Экран блокировки и выбор
причины — диалог (`bot/dialog.py`), как у профиля: «🔒 Заблокировать» и снятие выбранной причины действуют, только пока
открыт экран, который их показал, — кнопка старого сообщения (в том числе прежней версии) отвечает как устаревшая и
ничего не делает; диалог берётся до вызова агента, второе касание уходит мимо, отказ возвращает диалог. Снятие
одной ручной причины сразу с карточки — не подтверждение: перезапись, второе касание, пока идёт первое, молчит
(взятие нажатого сообщения). После удачи — карточка на месте и всплывашка; уведомление второй стороне выпускает
агент (тихая блокировка — молча).
"""
from __future__ import annotations

from html import escape
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Closure
from awgbot.agent.devices.model import Device, Parties
from awgbot.bot import dialog, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import BlockCB
from awgbot.bot.devices import issue, read
from awgbot.bot.handlers.admin.devices import card, common
from awgbot.bot.keyboards import blocks as blocks_kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.devices import block as words
from awgbot.render.devices.terms import MANUAL, manual

SILENT: Final = "silent"            # вид в данных кнопки: без уведомления
BLOCK: Final = "adm_dev_block"      # вид диалога экрана блокировки
UNBLOCK: Final = "adm_dev_unblock"  # вид диалога выбора причины


def _reasons(kind: str) -> list[str]:
    """Вид в данных кнопки → ручные причины агента; «all» — все три (снимаются стоящие)."""
    return list(MANUAL) if kind == "all" else [kind if kind == "user" else blocks_kb.ADMIN + kind]


async def on_menu_block(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, who: Who, db: Db, link: Link,
                        port: Any = None, **_: Any) -> None:
    """Экран блокировки и тумблер на нём: «уведомить» включён, пока кнопка не сказала иного; тумблер открывает
    диалог заново — действует только «🔒 Заблокировать» его экрана."""
    n = callback_data.ref
    try:
        d, parties = await common.sides(link, n)
    except RemoteError as e:
        await read.refused(cb, e, read.GONE)
        return
    await state.clear()
    await dialog.opened(state, BLOCK, n)
    await show.edit(cb, db, words.admin_ask(issue.title(d), common.owner_link(port, who, d, parties)),
                    blocks_kb.block_kb("dev", n, pause=None, notify=callback_data.kind != SILENT))
    await cb.answer()


async def _done(cb: CallbackQuery, db: Db, state: FSMContext, who: Who, link: Link, clock: Clock, port: Any, n: int,
                toast: str, data: dict[str, Any]) -> None:
    await outcome.done_here(cb, db, lambda: card.parts(link, clock, who, n, port), data, toast=toast,
                            trace=escape(toast, quote=False), state=state, who=who, link=link, clock=clock)


async def on_block(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, who: Who, db: Db, link: Link,
                   clock: Clock, port: Any = None, **data: Any) -> None:
    """«🔒 Заблокировать»: причина — по тумблеру в данных кнопки; карточка на месте и всплывашка."""
    n, silent = callback_data.ref, callback_data.kind == SILENT
    try:
        d, parties = await common.sides(link, n)
        async with dialog.acting(state, BLOCK, n):
            await link.of(blocks_api.Api, "blocks").device_block(n, blocks_kb.ADMIN + (SILENT if silent else "notified"))
    except RemoteError as e:
        await read.refused(cb, e, common.REFUSED)
        return
    await state.clear()
    said = words.blocked(issue.title(d), common.owner_name(who, d, parties), silent=silent)
    await _done(cb, db, state, who, link, clock, port, n, said, data)


async def on_menu_unblock(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, who: Who, db: Db,
                          link: Link, clock: Clock, port: Any = None, **data: Any) -> None:
    """«🔓 Разблокировать»: одна ручная причина — снимается сразу; несколько — выбор; ни одной (сняли, пока карточка
    висела) — свежая карточка."""
    n = callback_data.ref
    try:
        async with dialog.pressing(state, show.origin(cb)[2]):
            got = await common.sides(link, n, link.of(blocks_api.Api, "blocks").device.call(n))
            d: Device = got[0]
            parties: Parties = got[1]
            closure: Closure = got[2]
            stands = manual(frozenset(closure.reasons))
            if len(stands) > 1:
                await state.clear()
                await dialog.opened(state, UNBLOCK, n)
                await show.edit(cb, db, words.admin_unblock_ask(issue.title(d), common.owner_link(port, who, d, parties)),
                                blocks_kb.block_unblock_reasons("dev", n, stands))
                await cb.answer()
                return
            if stands:
                await link.of(blocks_api.Api, "blocks").device_unblock(n, stands)
            said = words.unblocked(issue.title(d), common.owner_name(who, d, parties)) if stands else ""
            await _done(cb, db, state, who, link, clock, port, n, said, data)
    except dialog.Taken:
        await cb.answer()
    except RemoteError as e:
        await read.refused(cb, e, common.REFUSED)


async def on_unblock(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, who: Who, db: Db, link: Link,
                     clock: Clock, port: Any = None, **data: Any) -> None:
    """Выбранная причина или «🔓 Снять все» экрана выбора — одним вызовом; карточка на месте и всплывашка."""
    n = callback_data.ref
    try:
        d, parties = await common.sides(link, n)
        async with dialog.acting(state, UNBLOCK, n):
            await link.of(blocks_api.Api, "blocks").device_unblock(n, _reasons(callback_data.kind))
    except RemoteError as e:
        await read.refused(cb, e, common.REFUSED)
        return
    await state.clear()
    said = words.unblocked(issue.title(d), common.owner_name(who, d, parties))
    await _done(cb, db, state, who, link, clock, port, n, said, data)


async def on_cancel(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, who: Who, db: Db, link: Link,
                    clock: Clock, port: Any = None, **_: Any) -> None:
    """«✖️ Отмена» и «⬅️ Отмена»: диалог закрыт, карточка на месте."""
    await state.clear()
    try:
        shown = await card.parts(link, clock, who, callback_data.ref, port)
    except RemoteError as e:
        await read.refused(cb, e, read.GONE)
        return
    await show.edit(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.devices.block")
    dev = F.target == "dev"
    router.callback_query(BlockCB.filter(dev & (F.action == "menu_block")))(on_menu_block)
    router.callback_query(BlockCB.filter(dev & (F.action == "block") & F.kind.in_((SILENT, "notified"))))(on_block)
    router.callback_query(BlockCB.filter(dev & (F.action == "menu_unblock")))(on_menu_unblock)
    router.callback_query(BlockCB.filter(dev & (F.action == "unblock") & F.kind.in_((SILENT, "notified", "user", "all"))))(
        on_unblock)
    router.callback_query(BlockCB.filter(dev & (F.action == "cancel")))(on_cancel)
    return router


__all__ = ["make_router"]
