"""stale.py — обработчик устаревшей кнопки.

Регистрируется ПОСЛЕДНИМ: сюда падает любое нажатие, которое не разобрал ни один экран, — кнопка из
меню прежней версии (другой набор полей данных кнопки), снятое действие, чужая роль. Без него такая
кнопка оставалась бы со спиннером. Ответ один: всплывашка, кнопки прочь, главная роли новым
сообщением.
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram import Router
from aiogram.types import CallbackQuery

from awgbot.bot import show
from awgbot.render import chat

# главная роли новым сообщением: (сообщение, данные обновления) — панели рисуют разделы
ShowMain = Callable[..., Awaitable[object]]


async def answer_stale(cb: CallbackQuery, show_main: ShowMain, **ctx: Any) -> None:
    """Ответ на устаревшую кнопку — один на всех; его зовут и обработчики, которые узнают снятое
    действие своего экрана. Кнопки не снялись — главная всё равно. Нажатие уже отвечено (обработчик
    ответил до отказа агента) — Telegram второй ответ отвергает, и слова всплывашки теряются, как в
    4.2.0; гашение и главная от этого не зависят."""
    try:
        await cb.answer(chat.STALE_MENU)
    except Exception:                                          # noqa: BLE001 — всплывашка не важнее главной
        pass
    bot, chat_id, mid = show.origin(cb)
    await show.dim(bot, chat_id, mid)
    await show_main(cb.message, **ctx)


def make_router(show_main: ShowMain) -> Router:
    """Свой маршрутизатор на каждый диспетчер; show_main(сообщение, **данные обновления) — главная
    роли новым сообщением."""
    router = Router(name="stale")

    @router.callback_query()
    async def stale_button(cb: CallbackQuery, **data: Any) -> None:
        await answer_stale(cb, show_main, **data)

    return router


__all__ = ["ShowMain", "answer_stale", "make_router"]
