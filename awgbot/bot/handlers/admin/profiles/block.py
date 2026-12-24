"""block.py — ручная блокировка профиля администратором и её снятие (нажатия `BlockCB` с целью `cli`; цель `dev` —
у раздела устройств, сюда не попадает).

Экран блокировки один: тумблер приостановки (только у подписки со сроком) и тумблер «уведомить», «✖️ Отмена» и
«🔒 Заблокировать». Состояние тумблеров — в данных кнопок, а не в диалоге: нажатие тумблера приходит сюда же с
новым состоянием, первое открытие (вид пуст) — оба включены. После блокировки и снятия — карточка на месте
экрана и всплывашка исхода (профиль пропал в ту же секунду — главная с той же всплывашкой; не собралась и
главная — на месте экрана след без кнопок словами всплывашки). Снятие: ручная причина одна (или ни одной) —
снимается сразу; несколько — выбор, что снять, или «🔓 Снять все» одним действием.

Экран блокировки и выбор причины — диалог (`bot/dialog.py`): «🔒 Заблокировать» и снятие выбранной причины действуют,
только пока открыт экран, который их показал, — кнопка из старого сообщения отвечает как устаревшая; диалог берётся
до вызова агента, отказ возвращает его. «🔓 Разблокировать» карточки с одной ручной причиной — не подтверждение:
снимает сразу.

Чего бот не решает: можно ли закрыть профиль (администратора и служебный — отказ агента), что делается с
подпиской и кому что сказать — агент по причине (`admin_notified` — сказать, `admin_silent` — молча); какие
причины стоят — `blocks.profile`, ручные из них — тип договора `ManualProfile`.
"""
from __future__ import annotations

from html import escape
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Closure
from awgbot.agent.people import api as people_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Sub
from awgbot.agent.users.model import Profile
from awgbot.bot import dialog, errors, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import BlockCB
from awgbot.bot.handlers.admin.profiles import card, common
from awgbot.bot.keyboards import blocks as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import blocks as words
from awgbot.render.clock import Clock
from awgbot.render.textfmt.atoms import toast

PROFILE: Final = "cli"
BLOCK: Final = "block:cli"              # вид диалога экрана блокировки
UNBLOCK: Final = "unblock:cli"          # вид диалога выбора причины


def _people(link: Link) -> Any:
    return link.of(people_api.Api, "people")


async def _done(cb: CallbackQuery, db: Db, link: Link, clock: Clock, p: Profile, said: str,
                data: dict[str, Any]) -> None:
    """Действие удалось: карточка на месте экрана блокировки и всплывашка `said`; профиль пропал в ту же секунду
    — главная с той же всплывашкой; не собралось ничего — след словами всплывашки (помощник показа)."""
    await outcome.done_here(cb, db, lambda: card.parts(link, clock, p), data, toast=toast(said),
                         trace=escape(said, quote=False), link=link, clock=clock)


async def on_menu_block(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, db: Db, link: Link,
                        **_: Any) -> None:
    """Экран блокировки; первое открытие — приостановка и уведомление включены, нажатие тумблера — новое
    состояние в данных кнопки."""
    first = not callback_data.kind
    notify = True if first else callback_data.kind == "notified"
    try:
        p = await common.profile(link, callback_data.ref)
        sub: Sub = await link.of(subscription_api.Api, "subscription").get(int(p.id))
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    pause = (True if first else callback_data.days >= 0) if sub.end is not None else None
    await state.clear()
    await dialog.opened(state, BLOCK, int(p.id))
    await show.edit(cb, db, words.block_profile_ask(p.name, pause=bool(pause)),
                    kb.block_kb(PROFILE, int(p.id), pause=pause, notify=notify))
    await cb.answer()


async def on_block(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                   **data: Any) -> None:
    """«🔒 Заблокировать»: `days` `-1` — без приостановки, `0` — до снятия."""
    notify = callback_data.kind == "notified"
    days = callback_data.days
    try:
        p = await common.profile(link, callback_data.ref)
        async with dialog.acting(state, BLOCK, int(p.id)):
            await _people(link).block(int(p.id), "admin_notified" if notify else "admin_silent",
                                      None if days < 0 else days)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await state.clear()
    await _done(cb, db, link, clock, p, words.profile_blocked(p.name, silent=not notify), data)


async def _unblock(cb: CallbackQuery, db: Db, link: Link, clock: Clock, p: Profile, reasons: list[str],
                   data: dict[str, Any], state: FSMContext | None = None) -> None:
    """Снять `reasons` одним действием и показать карточку; снимать нечего — без действия, исход тот же, что
    в 4.2.x (карточка и всплывашка). `state` — снятие из выбора причины: его диалог берётся до вызова агента."""
    try:
        if state is not None:
            async with dialog.acting(state, UNBLOCK, int(p.id)):
                await _people(link).unblock(int(p.id), reasons)
            await state.clear()
        elif reasons:
            await _people(link).unblock(int(p.id), reasons)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await _done(cb, db, link, clock, p, words.profile_unblocked(p.name), data)


async def on_menu_unblock(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, db: Db, link: Link,
                          clock: Clock, **data: Any) -> None:
    """«🔓 Разблокировать»: одна ручная причина или ни одной — снять сразу; несколько — выбор."""
    try:
        p = await common.profile(link, callback_data.ref)
        closure: Closure = await link.of(blocks_api.Api, "blocks").profile(int(p.id))
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    manual: list[str] = [r for r in common.MANUAL if r in closure.reasons]
    if len(manual) <= 1:
        # ни одной — «все»: агент снимает только стоящие, а ручная могла встать между чтением и нажатием
        await _unblock(cb, db, link, clock, p, manual or list(common.MANUAL), data)
        return
    await state.clear()
    await dialog.opened(state, UNBLOCK, int(p.id))
    await show.edit(cb, db, words.unblock_profile_ask(p.name), kb.block_unblock_reasons(PROFILE, int(p.id), manual))
    await cb.answer()


async def on_unblock(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                     **data: Any) -> None:
    """Выбранная причина или «🔓 Снять все» — одним действием."""
    kind = callback_data.kind
    reasons = list(common.MANUAL) if kind == "all" else [r for r in common.MANUAL if kb.kind_of(r) == kind]
    try:
        p = await common.profile(link, callback_data.ref)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await _unblock(cb, db, link, clock, p, reasons, data, state)


async def on_cancel(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                    **_: Any) -> None:
    """«✖️ Отмена» экрана блокировки и «⬅️ Отмена» выбора причины — диалог закрыт, карточка."""
    await state.clear()
    try:
        p = await common.profile(link, callback_data.ref)
        await show.edit(cb, db, *await card.parts(link, clock, p))
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.profiles.block")
    for action, handler in (("menu_block", on_menu_block), ("block", on_block), ("menu_unblock", on_menu_unblock),
                            ("unblock", on_unblock), ("cancel", on_cancel)):
        router.callback_query(BlockCB.filter((F.target == PROFILE) & (F.action == action)))(handler)
    return router


__all__ = ["make_router"]
