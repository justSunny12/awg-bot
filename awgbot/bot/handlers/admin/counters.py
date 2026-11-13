"""counters.py — часть пакета admin (см. __init__): экраны за счётчиками главной — «📶 Онлайн»,
«🟡 Истекают», «📊 Трафик» по профилям и по устройствам профиля — над клиентом агента.

Обработчики — на роутере панели и регистрируются там, где стояли в ней (панель импортирует этот
модуль на их месте): порядок проверки фильтров прежний. Чтения — пачками экрана (bot/screens/counters),
страница списка — по чату нажавшего.
"""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.handlers.admin.panel import router
from awgbot.bot.handlers.common import edit_nav
from awgbot.bot.screens import bridge
from awgbot.bot.screens import counters as ct


@router.callback_query(Menu.filter(F.action == "expiring"))
async def admin_expiring(cb: CallbackQuery, agent, who, store, state: FSMContext):
    await state.clear()
    await edit_nav(cb, store, *await ct.expiring_screen(agent, who, cb.message.chat.id, bridge.bot_username()))
    await cb.answer()


@router.callback_query(Menu.filter(F.action.in_(("traffic", "traffic_local"))))
async def admin_traffic_profiles(cb: CallbackQuery, agent, who, store):
    """«Назад» из разбивки по устройствам — в список по профилям (прежние
    кнопки «РФ-доступ» ведут туда же)."""
    await edit_nav(cb, store, *await ct.traffic_profiles_screen(agent, who, cb.message.chat.id, bridge.bot_username()))
    await cb.answer()


@router.callback_query(ClientCB.filter(F.action == "traffic"))
async def admin_traffic_devices(cb: CallbackQuery, callback_data: ClientCB, agent, who, store):
    """Трафик профиля по устройствам — колбэком (листание страниц отдаёт его заново)."""
    parts = await ct.traffic_devices_screen(agent, who, callback_data.client_id, cb.message.chat.id,
                                            bridge.bot_username())
    if parts is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)   # профиль сняли, пока экран висел
        return
    await edit_nav(cb, store, *parts)
    await cb.answer()


@router.callback_query(Menu.filter(F.action == "online"))
async def admin_online(cb: CallbackQuery, agent, who, store):
    await edit_nav(cb, store, *await ct.online_screen(agent, who, cb.message.chat.id, bridge.bot_username()))
    await cb.answer()


__all__ = ["admin_expiring", "admin_online", "admin_traffic_devices", "admin_traffic_profiles"]
