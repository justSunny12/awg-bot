"""days.py — «📢 Продление подписки»: на сколько дней продлеваем — пресетом или своим числом («✏️ Другое»).

План (`subscription.days_plan`) — только для показа, кому продлится и кому нет; начисление — одно действие при
рассылке. Своё число — от 1 до `DAYS_MAX`: дальше — опечатка, а не намерение.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from awgbot.agent.subscription.model import DaysPlan
from awgbot.bot import dialog, links, show, tidy
from awgbot.bot.callbacks import PresetCB
from awgbot.bot.handlers.admin.broadcast import common, draft
from awgbot.bot.inputs import parse_uint
from awgbot.bot.keyboards.broadcast import days as kb
from awgbot.bot.keyboards.broadcast.announcement import cancel
from awgbot.bot.place import Place
from awgbot.bot.states import Broadcast
from awgbot.bot.store import Db, content, nav
from awgbot.render.broadcast import days as words
from awgbot.render.broadcast.announcement import Row


def parts(rows: Sequence[Row], plan: Sequence[DaysPlan], port: Any) -> tuple[str, InlineKeyboardMarkup]:
    """Шаг дней: кому продлится и кому нет (бессрочные) — по плану, имена — из `rows`."""
    name = dict(rows)
    extended = [(int(e.profile), name[int(e.profile)]) for e in plan if not e.unlimited and int(e.profile) in name]
    unlimited = [(int(e.profile), name[int(e.profile)]) for e in plan if e.unlimited and int(e.profile) in name]
    return words.prompt(extended, unlimited, links.bot_name(port)), kb.days()


async def _rows(link: Any, got: dict[str, Any]) -> list[Row]:
    return common.rows(common.chosen(await common.owners(link), common.picked(got)))


async def on_preset(cb: CallbackQuery, callback_data: PresetCB, state: FSMContext, db: Db, **data: Any) -> None:
    got = await dialog.alive(state, common.KIND)
    _, place, mid = show.origin(cb)
    if callback_data.val == kb.OTHER:
        await show.edit(cb, db, words.other(common.DAYS_MAX), cancel())
        await db.run(content.add, place, mid)
        await cb.answer()
        return
    if not 1 <= int(callback_data.val) <= common.DAYS_MAX:
        raise SkipHandler()
    got = {**got, common.DAYS: int(callback_data.val)}
    rows = await _rows(data["link"], got)
    await state.update_data({common.DAYS: got[common.DAYS]})
    await state.set_state(Broadcast.text)
    await show.edit(cb, db, *draft.parts(rows, data.get("port"), got))
    await db.run(content.add, place, mid)
    await cb.answer()


async def on_typed(message: Message, state: FSMContext, db: Db, **data: Any) -> None:
    """Своё число дней: не в пределах — переспрос; иначе приглашение прислать текст новым сообщением, приглашение
    числа и ввод — прочь."""
    await show.keep_input(db, message)
    got = await state.get_data()
    n = parse_uint(message.text, 1, common.DAYS_MAX)
    if n is None:
        await show.ask_tracked(message, db, words.bad(common.DAYS_MAX), reply_markup=cancel())
        return
    got = {**got, common.DAYS: n}
    rows = await _rows(data["link"], got)
    await state.update_data({common.DAYS: n})
    await state.set_state(Broadcast.text)
    place = Place.of(message)
    if message.bot is not None:
        await tidy.cleanup_content(message.bot, db, place)
    await show.send_menu(message, db, *draft.parts(rows, data.get("port"), got))
    live = await db.run(nav.live, place)
    if live is not None:
        await db.run(content.add, place, live)


def make_router() -> Router:
    router = Router(name="admin.broadcast.days")
    router.callback_query(PresetCB.filter(F.kind == kb.KIND), Broadcast.days)(on_preset)
    router.message(Broadcast.days)(on_typed)
    return router


__all__ = ["make_router", "parts"]
