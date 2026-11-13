"""migprep.py — свой порт нового интерфейса перед переездом: приглашение и ввод.

Приглашение и служебные сообщения ведёт хранилище бота (`store` в данных диспетчера). Экран
подготовки со своим портом показывает интерфейс, порт и подсеть, как они развёрнуты сейчас, — его
данные пока строит прежний слой (migbridge).
"""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.common import ask_here, call, cleanup_content, reask, send_menu
from awgbot.bot.inputs import PORT_MAX, parse_uint
from awgbot.bot.states import MigrationPort

from . import migbridge
from ._router import router


# Регистрируется РАНЬШЕ общего edit_value: тот ловит любой act == "edit", а
# ключ "port" в SETTINGS_BOUNDS не значится — кнопка «Задать порт» упиралась бы
# в «Кнопка устарела — открой раздел заново».
@router.callback_query(SetCB.filter((F.sec == "mig_prep") & (F.act == "edit")))
async def migration_port_ask(cb: CallbackQuery, state: FSMContext, store):
    await state.set_state(MigrationPort.value)
    await ask_here(cb, store, state, texts.MIGRATION_ASK_PORT, "set_mig_prep")
    await cb.answer()


@router.message(MigrationPort.value)
async def migration_port_received(message: Message, state: FSMContext, store):
    raw = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    port = parse_uint(raw, 1, PORT_MAX)
    if port is None:
        await reask(message, store, state, "⚠️ Порт — число от 1 до 65535, попробуй ещё раз")
        return
    await state.clear()
    d = await migbridge.prepare_data(port)
    await cleanup_content(message.bot, store, message.chat.id)
    await send_menu(message, store, texts.migration_prepare_intro(d),
                    kb.migration_prepare_confirm(port))


__all__ = ["migration_port_ask", "migration_port_received"]
