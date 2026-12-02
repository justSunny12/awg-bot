"""block.py — ручная блокировка профиля администратором и её снятие (нажатия `BlockCB` с целью `cli`; цель `dev` —
у раздела устройств, сюда не попадает).

Экран блокировки один: тумблер приостановки (только у подписки со сроком) и тумблер «уведомить», «✖️ Отмена» и
«🔒 Заблокировать». Состояние тумблеров — в данных кнопок, а не в диалоге: нажатие тумблера приходит сюда же с
новым состоянием, первое открытие (вид пуст) — оба включены. После блокировки и снятия — карточка на месте
экрана и всплывашка исхода. Снятие: ручная причина одна (или ни одной) — снимается сразу; несколько — выбор, что
снять, или «🔓 Снять все» одним действием.

Чего бот не решает: можно ли закрыть профиль (администратора и служебный — отказ агента), что делается с
подпиской и кому что сказать — агент по причине (`admin_notified` — сказать, `admin_silent` — молча); какие
причины стоят — `blocks.profile`, ручные из них — тип договора `ManualProfile`.
"""
from __future__ import annotations

from typing import Any, Final, get_args

from aiogram import F, Router
from aiogram.types import CallbackQuery

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Closure, ManualProfile
from awgbot.agent.people import api as people_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Sub
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import BlockCB
from awgbot.bot.handlers.admin.profiles import card, common
from awgbot.bot.keyboards import blocks as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import blocks as words
from awgbot.render.clock import Clock
from awgbot.render.textfmt.atoms import Toast, toast

PROFILE: Final = "cli"
MANUAL: Final[tuple[str, ...]] = get_args(ManualProfile)        # по порядку договора
REFUSED: Final = {NO_PROFILE: Toast.no_profile}                 # профиль пропал между чтением и действием


def _people(link: Link) -> Any:
    return link.of(people_api.Api, "people")


async def _gone(cb: CallbackQuery) -> None:
    await cb.answer(Toast.no_profile, show_alert=True)


async def _card(cb: CallbackQuery, db: Db, link: Link, clock: Clock, p: Profile, said: str = "") -> None:
    """Карточка профиля на месте экрана блокировки и всплывашка `said` (пусто — пустой ответ)."""
    await show.edit(cb, db, *await card.parts(link, clock, p))
    await cb.answer(toast(said) if said else None)


async def on_menu_block(cb: CallbackQuery, callback_data: BlockCB, db: Db, link: Link, **_: Any) -> None:
    """Экран блокировки; первое открытие — приостановка и уведомление включены, нажатие тумблера — новое
    состояние в данных кнопки."""
    first = not callback_data.kind
    notify = True if first else callback_data.kind == "notified"
    p = await card.profile_of(link, callback_data.ref)
    if p is None:
        await _gone(cb)
        return
    try:
        sub: Sub = await link.of(subscription_api.Api, "subscription").get(int(p.id))
    except RemoteError as e:
        await common.refused(cb, e, REFUSED)
        return
    pause = (True if first else callback_data.days >= 0) if sub.end is not None else None
    await show.edit(cb, db, words.block_profile_ask(p.name, pause=bool(pause)),
                    kb.block_kb(PROFILE, int(p.id), pause=pause, notify=notify))
    await cb.answer()


async def on_block(cb: CallbackQuery, callback_data: BlockCB, db: Db, link: Link, clock: Clock, **_: Any) -> None:
    """«🔒 Заблокировать»: `days` `-1` — без приостановки, `0` — до снятия."""
    notify = callback_data.kind == "notified"
    days = callback_data.days
    p = await card.profile_of(link, callback_data.ref)
    if p is None:
        await _gone(cb)
        return
    try:
        await _people(link).block(int(p.id), "admin_notified" if notify else "admin_silent",
                                  None if days < 0 else days)
        await _card(cb, db, link, clock, p, words.profile_blocked(p.name, silent=not notify))
    except RemoteError as e:
        await common.refused(cb, e, REFUSED)


async def _unblock(cb: CallbackQuery, db: Db, link: Link, clock: Clock, p: Profile, reasons: list[str]) -> None:
    """Снять `reasons` одним действием и показать карточку; снимать нечего — без действия, исход тот же, что
    в 4.2.x (карточка и всплывашка)."""
    try:
        if reasons:
            await _people(link).unblock(int(p.id), reasons)
        await _card(cb, db, link, clock, p, words.profile_unblocked(p.name))
    except RemoteError as e:
        await common.refused(cb, e, REFUSED)


async def on_menu_unblock(cb: CallbackQuery, callback_data: BlockCB, db: Db, link: Link, clock: Clock,
                          **_: Any) -> None:
    """«🔓 Разблокировать»: одна ручная причина или ни одной — снять сразу; несколько — выбор."""
    p = await card.profile_of(link, callback_data.ref)
    if p is None:
        await _gone(cb)
        return
    try:
        closure: Closure = await link.of(blocks_api.Api, "blocks").profile(int(p.id))
    except RemoteError as e:
        await common.refused(cb, e, REFUSED)
        return
    manual: list[str] = [r for r in MANUAL if r in closure.reasons]
    if len(manual) <= 1:
        # ни одной — «все»: агент снимает только стоящие, а ручная могла встать между чтением и нажатием
        await _unblock(cb, db, link, clock, p, manual or list(MANUAL))
        return
    await show.edit(cb, db, words.unblock_profile_ask(p.name), kb.block_unblock_reasons(PROFILE, int(p.id), manual))
    await cb.answer()


async def on_unblock(cb: CallbackQuery, callback_data: BlockCB, db: Db, link: Link, clock: Clock, **_: Any) -> None:
    """Выбранная причина или «🔓 Снять все» — одним действием."""
    kind = callback_data.kind
    reasons = list(MANUAL) if kind == "all" else [r for r in MANUAL if kb.kind_of(r) == kind]
    p = await card.profile_of(link, callback_data.ref)
    if p is None:
        await _gone(cb)
        return
    await _unblock(cb, db, link, clock, p, reasons)


async def on_cancel(cb: CallbackQuery, callback_data: BlockCB, db: Db, link: Link, clock: Clock, **_: Any) -> None:
    """«✖️ Отмена» экрана блокировки и «⬅️ Отмена» выбора причины — карточка."""
    p = await card.profile_of(link, callback_data.ref)
    if p is None:
        await _gone(cb)
        return
    try:
        await _card(cb, db, link, clock, p)
    except RemoteError as e:
        await common.refused(cb, e, REFUSED)


def make_router() -> Router:
    router = Router(name="admin.profiles.block")
    for action, handler in (("menu_block", on_menu_block), ("block", on_block), ("menu_unblock", on_menu_unblock),
                            ("unblock", on_unblock), ("cancel", on_cancel)):
        router.callback_query(BlockCB.filter((F.target == PROFILE) & (F.action == action)))(handler)
    return router


__all__ = ["make_router"]
