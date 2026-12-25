"""targets.py — «📢 Объявление»: отметки профилей с листанием, тумблер «⏱ Продлить подписку», «➡️ Продолжить».

Вход один — с главной администратора; черновик — с чистого листа. Кнопка прежнего образца (`bc:mode`) ведёт сюда же.
Возврат из черновика («Отмена», «изменить» у «Кому», путь) — тот же экран: отметки, текст и картинки целы. С
продлением получают только предъявившие приглашение — не предъявившие снимаются с отметки.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.subscription.model import DaysPlan
from awgbot.bot import dialog, errors, outcome, paging, show
from awgbot.bot.broadcast import memo, wizard
from awgbot.bot.callbacks import BroadcastCB
from awgbot.bot.keyboards.broadcast import targets as kb
from awgbot.bot.states import Broadcast
from awgbot.bot.store import Db
from awgbot.render.broadcast import announcement as notice
from awgbot.render.broadcast import targets as words

MODE: Final = "mode"                   # кнопка прежнего образца: номер — с продлением или без


async def _show(cb: CallbackQuery, state: FSMContext, db: Db, data: dict[str, Any]) -> None:
    """Экран отметок по черновику; профилей нет вовсе — выбирать не из чего: черновик закрыт, главная."""
    got = await dialog.alive(state, memo.KIND)
    parts = await wizard.targets(data, got, show.origin(cb)[1])
    if parts is None:
        await state.clear()
        await outcome.done_here(cb, db, ("main", 0), data, toast=words.NO_PROFILES, state=state)
        return
    await show.edit(cb, db, *parts)
    await cb.answer()


async def on_pick(cb: CallbackQuery, callback_data: BroadcastCB, state: FSMContext, db: Db, **data: Any) -> None:
    paging.forget(show.origin(cb)[1], kb.SCREEN)
    await state.clear()
    await state.set_state(Broadcast.targets)
    await dialog.opened(state, memo.KIND)
    await state.update_data({memo.PICKED: [], memo.EXT: callback_data.action == MODE and bool(callback_data.ref)})
    await _show(cb, state, db, data)


async def on_again(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    """Экран отметок как есть: листание и возврат из черновика."""
    memo.cancel_show(show.origin(cb)[1].chat)
    got = await dialog.alive(state, memo.KIND)
    await state.set_state(Broadcast.targets)
    await _show(cb, state, db, data)
    await wizard.drop_album(cb, db, state, got)


async def on_ext(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    got = await dialog.alive(state, memo.KIND)
    ext = not memo.ext(got)
    if ext:
        ids = {int(p.id) for p in memo.active(await memo.owners(data["link"]))}
        await state.update_data({memo.PICKED: sorted(set(memo.picked(got)) & ids)})
    await state.update_data({memo.EXT: ext})
    await _show(cb, state, db, data)


async def on_toggle(cb: CallbackQuery, callback_data: BroadcastCB, state: FSMContext, db: Db, **data: Any) -> None:
    got = await dialog.alive(state, memo.KIND)
    await state.update_data({memo.PICKED: sorted(set(memo.picked(got)) ^ {int(callback_data.ref)})})
    await _show(cb, state, db, data)


async def on_all(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    """Отметить всех либо снять всех: когда отмечено уже всё (в том числе по одному), осмысленно только снять."""
    got = await dialog.alive(state, memo.KIND)
    owners = await memo.owners(data["link"])
    ids = [int(p.id) for p in (memo.active(owners) if memo.ext(got) else owners)]
    picked = set(memo.picked(got))
    await state.update_data({memo.PICKED: [] if ids and picked.issuperset(ids) else ids})
    await _show(cb, state, db, data)


async def _ask_days(cb: CallbackQuery, state: FSMContext, db: Db, plan: list[DaysPlan]) -> None:
    await state.set_state(Broadcast.days)
    await show.edit(cb, db, wizard.days_step(await dialog.alive(state, memo.KIND), plan))
    await cb.answer()


async def on_next(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    """Дальше: с продлением — дни, заново и у черновика, где они уже были: отмеченные могли смениться (бессрочным
    продлевать нечего: отмечены только они — выбран не тот режим); иначе — текст, а он уже прислан — проверка."""
    got = await dialog.alive(state, memo.KIND)
    link, picked = data["link"], memo.picked(got)
    rows = memo.chosen(await memo.owners(link), picked)
    if not rows:
        await errors.tell(cb, notice.NOBODY if picked else words.NO_TARGETS)
        return
    if memo.ext(got):
        plan: list[DaysPlan] = await memo.subscription(link).days_plan([n for n, _ in rows], 1)
        if all(e.unlimited for e in plan):
            await errors.tell(cb, words.ALL_UNLIMITED)
            return
        await state.update_data({memo.NAMES: rows, memo.DAYS: 0})
        await _ask_days(cb, state, db, plan)
        return
    await state.update_data({memo.NAMES: rows})
    await wizard.onward(cb, state, db, data)
    await cb.answer()


async def on_days(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    """«изменить» у «⏱ Продление»."""
    got = await dialog.alive(state, memo.KIND)
    await _ask_days(cb, state, db, await memo.subscription(data["link"]).days_plan([n for n, _ in memo.names(got)], 1))


def make_router() -> Router:
    router = Router(name="admin.broadcast.targets")
    for actions, handler in ((("pick", MODE), on_pick), (("targets",), on_again), (("ext",), on_ext), (("tgl",), on_toggle),
                             (("all",), on_all), (("next",), on_next), (("days",), on_days)):
        router.callback_query(BroadcastCB.filter(F.action.in_(actions)))(handler)
    return router


__all__ = ["make_router"]
