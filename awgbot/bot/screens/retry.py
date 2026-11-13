"""retry.py — «🔄 Повторить» под заглушкой «агент не отвечает».

Заглушка администратора (bot/errors.py) несёт кнопку с экраном реестра, на котором
агент замолчал (вид и ссылка; не из реестра — главная). Нажатие собирает этот экран
заново: агент ответил — экран встаёт на место заглушки и становится живым меню
(прежнее гаснет, как при любом переходе); снова молчит — заглушка остаётся, человек
слышит всплывашку тех же слов.

attach(dp) — подключение к диспетчеру роли: слой заглушек — внутренний, вокруг
каждого обработчика (роль, которую кладёт AccessMiddleware, уже в данных), и
обработчик кнопки на самом диспетчере — раньше роутеров ролей, у которых бывают
широкие фильтры колбэков.
"""
from __future__ import annotations

from aiogram import Dispatcher
from aiogram.types import CallbackQuery

from awgbot.bot.callbacks import RetryCB


async def on_retry(cb: CallbackQuery, callback_data: RetryCB, services, state=None,
                   role: str = "", client=None) -> None:
    """Экран (kind, ref) заново; нет такого экрана — главная роли."""
    from awgbot.bot import screens
    from awgbot.bot.agent.client import AgentDown
    from awgbot.bot.errors import error_toast
    from awgbot.bot.handlers.common import edit_nav
    chat_id = cb.message.chat.id
    try:
        parts = await screens.render(callback_data.kind, callback_data.ref, services=services, role=role,
                                     client=client, chat_id=chat_id, state=state)
        if parts is None:
            parts = await screens.render("main", services=services, role=role, client=client, chat_id=chat_id)
    except AgentDown as e:
        await cb.answer(error_toast(e))
        return
    await cb.answer()
    if parts is None:
        return
    await edit_nav(cb, services, *parts)


def attach(dp: Dispatcher) -> None:
    """Слой заглушек и «🔄 Повторить» — диспетчеру роли."""
    from awgbot.bot.errors import Stubs
    stubs = Stubs()
    dp.message.middleware(stubs)
    dp.callback_query.middleware(stubs)
    dp.callback_query.register(on_retry, RetryCB.filter())


__all__ = ["attach", "on_retry"]
