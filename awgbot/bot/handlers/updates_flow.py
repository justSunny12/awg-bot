"""
handlers/updates_flow.py — «В меню» на итоге обновления. Диалог и ход набора,
«Не уведомлять» и тумблер уведомлений — handlers/fleetacts.

«В меню» пока у прежнего слоя: снятие кнопок прочих окон итога ведёт общий со
стартом процесса счёт снятий (handlers/common), а главная роли новым
сообщением — реестр экранов над сервисами.
"""

from __future__ import annotations

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.bot.handlers.common import dismiss_update_reports


async def menu(cb: CallbackQuery, services, state: FSMContext, *, return_panel) -> None:
    """«В меню» на итоге self-update: текст остаётся в истории с одной «Скрыть»
    (след на сутки), у прочих окон обновления кнопки снимаются (живой должна
    быть одна кнопка); меню — новым сообщением."""
    from awgbot.bot import keyboards as kb
    await cb.answer()
    await state.clear()
    try:
        await cb.message.edit_reply_markup(reply_markup=kb.hide_only())
    except Exception:                                 # noqa: BLE001
        pass
    await dismiss_update_reports(cb.bot, services,
                                 keep=(cb.message.chat.id, cb.message.message_id))
    await return_panel(cb.message, services)
