"""door.py — нажатие двери: слово в тексте богатого сообщения, ведущее на экран (`GoCB`, данные — `go:<параметр>`).

Параметр — тот же, что у `/start <параметр>`, и таблица «параметр → экран» одна (`home.screen_of`, виды
списков — `lists`); отличается место. Дверь в живом меню открывает экран на его месте: диалог сброшен, служебное
(приглашение, ввод, выданное) убрано — шаг пути над вводом и есть отмена. Дверь в прочем сообщении (уведомление)
открывает экран новым меню внизу, а само сообщение остаётся как есть; второе касание, пока первое ещё открывает, —
молча, иначе живых меню стало бы два.

Экрана нет (объект пропал, не собрался) — слова устаревшей кнопки и главная роли там же, где был бы экран. Параметр,
который у роли не ведёт никуда, — устаревшая кнопка (`stale`).
"""
from __future__ import annotations

from typing import Any

from aiogram import Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.bot import lists, presses, screens, show, tidy
from awgbot.bot.callbacks import GoCB
from awgbot.bot.handlers import home
from awgbot.bot.store import Db, nav
from awgbot.render import chat, links
from awgbot.render.panel import admin as words


async def on_door(cb: CallbackQuery, callback_data: GoCB, state: FSMContext, db: Db, **data: Any) -> None:
    to = callback_data.to
    screen = None if to == links.REFRESH else home.screen_of(data, to)
    listed = None if screen is not None else links.parse(to)     # список, ставший экраном раздела, — экран реестра
    measure = home.measure_of(data) if to == links.REFRESH else None
    known = listed is not None and lists.kind_for(listed.kind, data["role"], data["br"]) is not None
    if screen is None and measure is None and not known:
        raise SkipHandler()
    bot, place, mid = show.origin(cb)
    live = await db.run(nav.live, place) == mid
    if not live and presses.earlier(cb):
        await cb.answer()
        return
    await state.clear()
    ctx = screens.context(data, place=place, state=state, db=db)
    parts: screens.Parts | None = None
    if measure is not None:
        await cb.answer(words.REFRESHING)
        await measure(data["link"])
    elif listed is not None:
        parts = await lists.first_page(listed, new=not live, **ctx)
    elif screen is not None:
        parts = await screens.render(*screen, data, place=place, state=state, db=db)
    found = parts is not None
    if parts is None:
        parts = await home.render_main(**ctx)
    if parts is not None and live:
        await tidy.cleanup_content(bot, db, place, keep=mid)
        await show.edit_nav(cb, db, *parts)
    elif parts is not None:
        await show.send_menu_to(bot, db, place, *parts)
    if measure is None:
        # после показа: опоздавший ответ Telegram отвергает, и экран из-за него не должен пропасть
        await cb.answer(None if found else chat.STALE_MENU)


def make_router() -> Router:
    """Свой маршрутизатор на каждый диспетчер."""
    router = Router(name="door")
    router.callback_query(GoCB.filter())(on_door)
    return router


__all__ = ["make_router", "on_door"]
