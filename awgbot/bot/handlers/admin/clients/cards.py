"""cards.py — часть пакета clients (см. __init__): «👥 Профили» и карточка профиля над клиентом агента.

Чтения — пачкой экрана (bot/screens/profcard). Профиль администратора карточки не имеет: его
«карточка» — главная (реестр экранов, мост к прежнему слою); профиля нет или нажал не
администратор — всплывашка «профиля нет», как прежде. Регистрируются на роутере пакета сразу за
card.py — там, где стояли прежние обработчики списка и карточки; их фильтры с прочими не пересекаются.
"""
from __future__ import annotations

from typing import Any

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.handlers.common import edit
from awgbot.bot.screens import bridge
from awgbot.bot.screens import profcard as pc
from awgbot.bot.screens import profiles as pf
from .card import router

ROLE = "admin"


async def card_parts(agent, number: int | None, bot_username: str) -> tuple[str, Any] | None:
    """(текст, клавиатура) карточки профиля; профиля нет или он администратора — `None`."""
    data = await pc.card_data(agent, number)
    if data is None or data["client"].admin:
        return None
    return pc.card_parts(data, bot_username)


async def show_card(cb: CallbackQuery, agent, number: int | None, *, answer: bool = True) -> None:
    """Карточка на месте сообщения под кнопкой; профиль администратора — главная. `answer=False` —
    вызывающий ответит своей всплывашкой (кроме «профиля нет»: она — единственный ответ, иначе
    теряется)."""
    data = await pc.card_data(agent, number)
    if data is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    if data["client"].admin:
        await bridge.edit_screen(cb, "main", 0, ROLE)        # профиль администратора — главная
    else:
        await edit(cb, *pc.card_parts(data, await pf.bot_name(cb.bot)))
    if answer:
        await cb.answer()


@router.callback_query(Menu.filter(F.action == "clients"))
async def clients_list(cb: CallbackQuery, agent, state: FSMContext):
    # Профиль администратора скрыт: его устройства и РФ-доступ — на главной.
    await state.clear()
    await cb.answer()
    await edit(cb, *await pc.list_screen(agent, cb.message.chat.id))


@router.callback_query(ClientCB.filter(F.action == "open"))
async def profile_open(cb: CallbackQuery, callback_data: ClientCB, agent, state: FSMContext):
    await state.clear()
    await show_card(cb, agent, callback_data.client_id)


__all__ = ["card_parts", "clients_list", "profile_open", "show_card"]
