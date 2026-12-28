"""block.py — ручная блокировка профиля администратором и её снятие (нажатия `BlockCB` с целью `cli`; цель `dev` —
у раздела устройств, сюда не попадает), слоями над карточкой.

Вопрос блокировки — с тумблером приостановки (только у подписки со сроком) и «уведомить». Их состояние — в данных кнопок:
нажатие тумблера приходит сюда же с новым состоянием, первое открытие (вид пуст) — оба включены. Снятие: ручная причина
одна (или ни одной) — снимается сразу; две — выбор, какую снять, или «🔓 Снять все» одним действием; сняли одну из двух —
профиль остаётся закрытым, и всплывашка говорит об этом.

Вопрос и выбор — диалог (`bot/dialog.py`): действуют, только пока открыты, берутся до вызова агента, отказ возвращает их.

Чего бот не решает: можно ли закрыть профиль, что делается с подпиской и кому что сказать — агент по причине
(`admin_notified` — сказать, `admin_silent` — молча); какие причины стоят — `blocks.profile`, ручные из них — тип
договора `ManualProfile`.
"""
from __future__ import annotations

from html import escape
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.people import api as people_api
from awgbot.bot import dialog, errors, outcome, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import BlockCB
from awgbot.bot.handlers.admin.profiles import common
from awgbot.bot.keyboards import blocks as kb
from awgbot.bot.keyboards.profiles.terms import CARD, TARGET, cancel
from awgbot.bot.middleware import arrows_of, gateways_of
from awgbot.bot.profiles import card
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import blocks as words
from awgbot.render.clock import Clock
from awgbot.render.textfmt.atoms import toast

BLOCK: Final = "block:cli"              # вид диалога вопроса блокировки
UNBLOCK: Final = "unblock:cli"          # вид диалога выбора причины


def _people(link: Link) -> Any:
    return link.of(people_api.Api, "people")


async def _done(cb: CallbackQuery, db: Db, n: int, said: str, state: FSMContext, link: Link, clock: Clock,
                data: dict[str, Any]) -> None:
    await state.clear()
    await outcome.done_here(cb, db, (CARD, n), data, toast=toast(said), trace=escape(said, quote=False), state=state,
                            link=link, clock=clock)


async def on_menu_block(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                        **data: Any) -> None:
    """Вопрос; нажатие тумблера — он же с новым состоянием."""
    s = await card.pressed(cb, callback_data.ref, state, db, link, clock, data)
    if s is None:
        return
    first = not callback_data.kind
    on = first or callback_data.kind == "notified"
    pause = (first or callback_data.days >= 0) if s.sub.end is not None else None
    await state.clear()
    await state.update_data({common.NAME: s.p.name})
    await dialog.opened(state, BLOCK, s.id)
    await show.over(cb, db, CARD, s.id, (words.block_profile_ask(s.p.name, pause=pause), kb.block_rows(
        TARGET, s.id, cancel(s.id), pause=pause, notify=on)), data, card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
    await cb.answer()


async def on_block(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                   **data: Any) -> None:
    """«🔒 Заблокировать»: `days` `-1` — без приостановки, `0` — до снятия."""
    n, on, days = callback_data.ref, callback_data.kind == "notified", callback_data.days
    try:
        async with dialog.acting(state, BLOCK, n) as opened:
            await _people(link).block(n, "admin_notified" if on else "admin_silent", None if days < 0 else days)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await _done(cb, db, n, words.profile_blocked(str(opened.get(common.NAME) or ""), silent=not on), state, link, clock, data)


async def on_menu_unblock(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                          **data: Any) -> None:
    """«🔓 Разблокировать»: одна ручная причина или ни одной — снять сразу; две — выбор."""
    s = await card.pressed(cb, callback_data.ref, state, db, link, clock, data)
    if s is None:
        return
    manual: list[str] = [r for r in common.MANUAL if r in s.closure.reasons]
    if len(manual) > 1:
        await state.clear()
        await state.update_data({common.NAME: s.p.name})
        await dialog.opened(state, UNBLOCK, s.id)
        await show.over(cb, db, CARD, s.id, (words.UNBLOCK_PROFILE_ASK, kb.unblock_rows(
            TARGET, s.id, manual, cancel(s.id))), data, card.parts(clock, s, arrows=arrows_of(data), gateways=gateways_of(data)))
        await cb.answer()
        return
    try:
        # ни одной — «все»: агент снимает только стоящие, а ручная могла встать между чтением и нажатием
        await _people(link).unblock(s.id, manual or list(common.MANUAL))
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    await _done(cb, db, s.id, words.profile_unblocked(s.p.name), state, link, clock, data)


async def on_unblock(cb: CallbackQuery, callback_data: BlockCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                     **data: Any) -> None:
    """Выбранная причина или «🔓 Снять все» — одним действием."""
    n, kind = callback_data.ref, callback_data.kind
    reasons = list(common.MANUAL) if kind == kb.EVERY else [r for r in common.MANUAL if kb.kind_of(r) == kind]
    try:
        async with dialog.acting(state, UNBLOCK, n) as opened:
            await _people(link).unblock(n, reasons)
    except RemoteError as e:
        await errors.refused(cb, e, common.GONE)
        return
    said = words.one_lifted(reasons[0]) if len(reasons) == 1 else words.profile_unblocked(str(opened.get(common.NAME) or ""))
    await _done(cb, db, n, said, state, link, clock, data)


def make_router() -> Router:
    router = Router(name="admin.profiles.block")
    for action, handler in (("menu_block", on_menu_block), ("block", on_block), ("menu_unblock", on_menu_unblock),
                            ("unblock", on_unblock)):
        router.callback_query(BlockCB.filter((F.target == TARGET) & (F.action == action)))(handler)
    return router


__all__ = ["make_router"]
