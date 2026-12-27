"""stale.py — обработчик устаревшей кнопки.

Регистрируется ПОСЛЕДНИМ: сюда падает любое нажатие, которое не разобрал ни один экран, — кнопка из
меню прежней версии (другой набор полей данных кнопки), снятое действие, чужая роль. Без него такая
кнопка оставалась бы со спиннером. Ответ один: всплывашка, кнопки прочь, главная роли новым
сообщением; второе нажатие, пока первое под тем же сообщением ещё обрабатывается, — молча, только снять спиннер
(`bot/presses.py`): сообщение перерисует и исход скажет первое. Сюда же вход отправляет нажатие вовсе без сообщения (Telegram прислал вместо него
`inline_message_id`): разбирать его экрану не на чем.
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.bot import presses, screens, show
from awgbot.bot.place import Place
from awgbot.render import chat

# главная роли новым сообщением: (бот, место, данные обновления) — панели рисуют разделы
ShowMain = Callable[..., Awaitable[object]]


async def answer_stale(cb: CallbackQuery, show_main: ShowMain, **ctx: Any) -> None:
    """Ответ на устаревшую кнопку — один на всех; его зовут вход и маршрутизатор `stale`. Кнопки не снялись — главная всё равно. Нажатие уже отвечено (обработчик
    ответил до отказа агента) — Telegram второй ответ отвергает, и слова всплывашки теряются, как в
    4.2.0; гашение и главная от этого не зависят. Сообщения у нажатия нет — гасить нечего, главная идёт
    в личный чат нажавшего: бот работает только в личных чатах, и номер такого чата — номер человека."""
    bot = cb.bot
    if bot is None:
        raise RuntimeError("callback query without a bot")
    busy = presses.earlier(cb)
    try:
        await cb.answer(None if busy else chat.STALE_MENU)
    except Exception:                                          # noqa: BLE001 — всплывашка не важнее главной
        pass
    if busy:
        return
    state = ctx.get("state")
    if isinstance(state, FSMContext):
        await state.clear()                                    # новая главная сносит меню с приглашением: ввода больше нет
    msg = cb.message
    if msg is not None:
        await show.dim(bot, msg.chat.id, msg.message_id)
    # бот и место уходят первыми аргументами; служебные имена в данных обновления дали бы второе значение того же имени
    await show_main(bot, Place.of(msg) if msg is not None else Place(cb.from_user.id), **screens.context(ctx))


def make_router(show_main: ShowMain) -> Router:
    """Свой маршрутизатор на каждый диспетчер; show_main(бот, место, **данные обновления) — главная
    роли новым сообщением на это место."""
    router = Router(name="stale")

    @router.callback_query()
    async def stale_button(cb: CallbackQuery, **data: Any) -> None:
        await answer_stale(cb, show_main, **data)

    return router


__all__ = ["ShowMain", "answer_stale", "make_router"]
