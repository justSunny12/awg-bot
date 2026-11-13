"""home.py — панель бота шлюза над клиентом агента: /start, «⬅️ Панель», прежняя «🔄 Обновить»
из старых меню, ссылка «обновлено … 🔄» в тексте панели и «🩺 Здоровье».

Чтения — договор шлюза (bot/screens/gwbot). `/start` администратора доказывает диалог с этим ботом:
отметку пишет агент (`gw.admin_mark`) — с ней у шлюза свой канал к администратору, и первая панель
после установки больше не нужна. Панель после перезапуска бота и первая панель после установки
показываются без события (их зовёт старт процесса) — это прежняя сборка (panel.py).
"""
from __future__ import annotations

from typing import Any

from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot import texts, ui
from awgbot.bot.callbacks import GwCB
from awgbot.bot.handlers.common import call, edit_nav, purge_menus, send_menu
from awgbot.bot.screens import gwbot
from awgbot.common import listlink

from ._router import router


async def show_panel(target: Message, agent: Any, store: Any, cb: CallbackQuery | None = None,
                     fresh: bool = False, keep_id: int | None = None) -> None:
    """Панель — через нав-помощники: одно живое меню в чате, прошлое гаснет, история ведётся для
    /start. `cb` — правкой сообщения под кнопкой; иначе новым сообщением."""
    text, markup = await gwbot.panel_parts(agent, target.bot, fresh=fresh)
    if cb is not None:
        await edit_nav(cb, store, text, markup)
    else:
        await send_menu(target, store, text, markup, keep_id=keep_id)


@router.message(CommandStart())
async def gw_start(message: Message, state: FSMContext, agent, store, command: CommandObject | None = None):
    await state.clear()
    # диалог есть — администратор активирован в этом боте, первая панель не нужна
    if message.from_user is not None:
        await agent.gw.admin_mark(message.from_user.id)
    payload = ((command.args if command is not None else "") or "").strip()
    if payload == texts.REFRESH_PAYLOAD:
        await _refresh_by_link(message, agent, store)
        return
    from awgbot.bot import lists
    lst = listlink.parse(payload)
    if lst is not None and await lists.open_link(message, store, "admin", None, lst):
        return                                        # экран со всем списком (хвост «и ещё N»)
    await purge_menus(message.bot, store, message.chat.id)
    await show_panel(message, agent, store)


async def _refresh_by_link(message: Message, agent: Any, store: Any) -> None:
    """«обновлено … 🔄» в тексте панели — ссылка /start refresh: Telegram шлёт команду новым
    сообщением, бот её сразу убирает (как у экрана трафика бота сервера) и перечитывает панель
    живьём на месте живого меню."""
    try:
        await message.delete()
    except Exception:                                  # noqa: BLE001
        pass
    text, markup = await gwbot.panel_parts(agent, message.bot, fresh=True)
    nav_id = await call(store.get_nav_message_id, message.chat.id)
    if nav_id is not None:
        try:
            await message.bot.edit_message_text(text, chat_id=message.chat.id, message_id=nav_id,
                                                reply_markup=markup)
            return
        except TelegramBadRequest as e:
            if "message is not modified" in str(e):
                return                                 # панель уже такая (два нажатия за секунду)
        except Exception:                              # noqa: BLE001
            pass                                       # меню старое или удалено — новым
    await send_menu(message, store, text, markup)


@router.callback_query(GwCB.filter(F.action == "panel"))
async def gw_panel(cb: CallbackQuery, state: FSMContext, agent, store):
    await cb.answer()
    await state.clear()
    await show_panel(cb.message, agent, store, cb)


@router.callback_query(GwCB.filter(F.action == "refresh"))
async def gw_refresh(cb: CallbackQuery, state: FSMContext, agent, store):
    """Прежняя кнопка «🔄 Обновить» из старых меню в чатах: панель живьём."""
    await state.clear()
    await cb.answer("Снимаю показания…")
    await show_panel(cb.message, agent, store, cb, fresh=True)


@router.callback_query(GwCB.filter(F.action == "health"))
async def gw_health(cb: CallbackQuery, agent, store):
    await cb.answer(ui.Toast.checking)
    await edit_nav(cb, store, *await gwbot.health_parts(agent))


__all__ = ["gw_health", "gw_panel", "gw_refresh", "gw_start", "show_panel"]
