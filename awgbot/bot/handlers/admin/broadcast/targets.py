"""targets.py — «📢 Объявление»: адресаты с отметками и листанием, тумблер «С продлением подписки», «Далее».

Вход один — с главной администратора; черновик — с чистого листа. Кнопка прежнего образца (`bc:mode`) ведёт сюда же.
С продлением получают только предъявившие приглашение — не предъявившие снимаются с отметки; у имён — пометки
подписки (бессрочная, истекла), их бот берёт из `subscription.list`, а не решает сам.
"""
from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.subscription.model import Sub
from awgbot.agent.users.model import Profile
from awgbot.bot import dialog, paging, show
from awgbot.bot.callbacks import BroadcastCB
from awgbot.bot.handlers.admin.broadcast import common, days, draft
from awgbot.bot.keyboards.broadcast import targets as kb
from awgbot.bot.keyboards.common import to_menu
from awgbot.bot.states import Broadcast
from awgbot.bot.store import Db, content
from awgbot.render.broadcast import targets as words
from awgbot.render.clock import Clock


async def _marks(link: Any, clock: Clock, shown: list[Profile]) -> dict[int, str]:
    subs: list[Sub] = await common.subscription(link).list([int(p.id) for p in shown])
    by = {int(s.profile): s for s in subs}
    return {int(p.id): words.mark(clock, by.get(int(p.id))) for p in shown}


async def _show(cb: CallbackQuery, state: FSMContext, db: Db, data: dict[str, Any]) -> None:
    """Экран адресатов по черновику; профилей нет вовсе — выбирать не из чего, черновик закрыт."""
    got = await dialog.alive(state, common.KIND)
    link = data["link"]
    ext = bool(got.get(common.EXT))
    owners = await common.owners(link)
    if not owners:
        await state.clear()
        await show.edit(cb, db, words.NO_PROFILES, to_menu())
        return
    shown = common.active(owners) if ext else owners
    marks = await _marks(link, data["clock"], shown) if ext and shown else {}
    rows = [(int(p.id), str(p.name), marks.get(int(p.id), "")) for p in shown]
    picked = set(common.picked(got))
    place = show.origin(cb)[1]
    await show.edit(cb, db, words.text(len(picked), ext), kb.targets(rows, picked, ext, paging.page_of(place, kb.SCREEN)))


async def _open(cb: CallbackQuery, state: FSMContext, db: Db, ext: bool, data: dict[str, Any]) -> None:
    await state.clear()
    await state.set_state(Broadcast.targets)
    await dialog.opened(state, common.KIND)
    await state.update_data({common.PICKED: [], common.EXT: ext})
    await _show(cb, state, db, data)
    await cb.answer()


async def on_pick(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    await _open(cb, state, db, False, data)


async def on_mode(cb: CallbackQuery, callback_data: BroadcastCB, state: FSMContext, db: Db, **data: Any) -> None:
    """Кнопка прежнего образца — тот же экран адресатов."""
    await _open(cb, state, db, bool(callback_data.ref), data)


async def on_ext(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    got = await dialog.alive(state, common.KIND)
    ext = not bool(got.get(common.EXT))
    if ext:
        ids = {int(p.id) for p in common.active(await common.owners(data["link"]))}
        await state.update_data({common.PICKED: sorted(set(common.picked(got)) & ids)})
    await state.update_data({common.EXT: ext})
    await _show(cb, state, db, data)
    await cb.answer()


async def on_again(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    """Экран адресатов как есть — по нему листаются страницы и на него ведёт «⬅️ Назад» шага дней."""
    await dialog.alive(state, common.KIND)
    await state.set_state(Broadcast.targets)
    await _show(cb, state, db, data)
    await cb.answer()


async def on_toggle(cb: CallbackQuery, callback_data: BroadcastCB, state: FSMContext, db: Db, **data: Any) -> None:
    got = await dialog.alive(state, common.KIND)
    picked = set(common.picked(got)) ^ {int(callback_data.ref)}
    await state.update_data({common.PICKED: sorted(picked)})
    await _show(cb, state, db, data)
    await cb.answer()


async def on_all(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    """Отметить всех либо снять всех: когда отмечено уже всё (в том числе по одному), осмысленно только снять."""
    got = await dialog.alive(state, common.KIND)
    owners = await common.owners(data["link"])
    ids = [int(p.id) for p in (common.active(owners) if got.get(common.EXT) else owners)]
    picked = set(common.picked(got))
    await state.update_data({common.PICKED: [] if ids and picked.issuperset(ids) else ids})
    await _show(cb, state, db, data)
    await cb.answer()


async def on_next(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    """Дальше: с продлением — дни (бессрочным продлевать нечего: отмечены только они — выбран не тот режим), иначе —
    приглашение прислать текст."""
    got = await dialog.alive(state, common.KIND)
    link, port = data["link"], data.get("port")
    chosen = common.chosen(await common.owners(link), common.picked(got))
    if not chosen:
        await cb.answer(words.NO_TARGETS, show_alert=True)
        return
    if got.get(common.EXT):
        plan = await common.subscription(link).days_plan([int(p.id) for p in chosen], 1)
        if all(e.unlimited for e in plan):
            await cb.answer(words.ALL_UNLIMITED, show_alert=True)
            return
        await state.set_state(Broadcast.days)
        await show.edit(cb, db, *days.parts(common.rows(chosen), plan, port))
        await cb.answer()
        return
    await state.set_state(Broadcast.text)
    await show.edit(cb, db, *draft.parts(common.rows(chosen), port, got))
    # приглашение — служебное: уходит, когда придёт превью или выход
    _, place, mid = show.origin(cb)
    await db.run(content.add, place, mid)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.broadcast.targets")
    router.callback_query(BroadcastCB.filter(F.action == "pick"))(on_pick)
    router.callback_query(BroadcastCB.filter(F.action == "mode"))(on_mode)
    router.callback_query(BroadcastCB.filter(F.action == "ext"))(on_ext)
    router.callback_query(BroadcastCB.filter(F.action == "targets"))(on_again)
    router.callback_query(BroadcastCB.filter(F.action == "tgl"))(on_toggle)
    router.callback_query(BroadcastCB.filter(F.action == "all"))(on_all)
    router.callback_query(BroadcastCB.filter(F.action == "next"))(on_next)
    return router


__all__ = ["make_router"]
