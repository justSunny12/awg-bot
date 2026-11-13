"""wizard.py — часть пакета clients (см. __init__): шаги нового профиля до срока — имя, устройства,
трафик (пресетами или числом). Ни базы, ни агента: значения копятся в данных диалога, живое меню и
служебные сообщения ведёт хранилище бота (`store`). Профиль заводит последний шаг — выбор срока
(create.py)."""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.callbacks import Menu, PresetCB
from awgbot.bot.inputs import PROFILE_NAME_MAX, TRAFFIC_GB_MAX, parse_uint
from awgbot.bot.handlers.common import call, edit, ask_here, cleanup_content, send_menu, reask
from awgbot.bot.states import CreateClient
from .card import router


# ─────────────────────────────────────────────────────────────────────────────
# Новый профиль: имя → устройства → трафик → срок (пресетами)
# ─────────────────────────────────────────────────────────────────────────────

@router.callback_query(Menu.filter(F.action == "add_client"))
async def add_client_start(cb: CallbackQuery, store, state: FSMContext):
    await state.set_state(CreateClient.name)
    await ask_here(cb, store, state, texts.NEW_PROFILE_NAME, "main")
    await cb.answer()


@router.message(CreateClient.name)
async def add_client_name(message: Message, store, state: FSMContext):
    name = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    if not name:
        await reask(message, store, state, texts.NAME_EMPTY)
        return
    if len(name) > PROFILE_NAME_MAX:                  # договор агента длиннее не примет — переспросить словами
        await reask(message, store, state, texts.name_too_long(PROFILE_NAME_MAX))
        return
    await state.update_data(name=name)
    await state.set_state(CreateClient.limit)
    await cleanup_content(message.bot, store, message.chat.id)
    await send_menu(message, store, texts.new_profile_devs(name), kb.new_profile_devs_kb())


@router.callback_query(PresetCB.filter(F.kind == "new_devs"), CreateClient.limit)
async def add_client_devs_preset(cb: CallbackQuery, callback_data: PresetCB, store, state: FSMContext):
    data = await state.get_data()
    name = data.get("name") or ""
    if callback_data.val < 0:
        await ask_here(cb, store, state, texts.new_profile_devs_other(name), "main")
        await cb.answer()
        return
    await _devs_chosen(cb.message, store, state, name, int(callback_data.val), via_cb=cb)


async def _devs_chosen(message: Message, store, state: FSMContext, name: str, limit: int,
                       via_cb: CallbackQuery | None = None) -> None:
    await state.update_data(limit=limit)
    await state.set_state(CreateClient.traffic)
    text, markup = texts.new_profile_traffic(name, limit), kb.new_profile_traffic_kb()
    if via_cb is not None:
        await edit(via_cb, text, markup)
        await via_cb.answer()
        return
    await cleanup_content(message.bot, store, message.chat.id)
    await send_menu(message, store, text, markup)


@router.message(CreateClient.limit)
async def add_client_limit(message: Message, store, state: FSMContext):
    raw = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    limit = parse_uint(raw)
    if limit is None:
        await reask(message, store, state, texts.NUMBER_BAD_LIMIT)
        return
    name = (await state.get_data()).get("name") or ""
    await _devs_chosen(message, store, state, name, limit)


@router.callback_query(PresetCB.filter(F.kind == "new_traffic"), CreateClient.traffic)
async def add_client_traffic_preset(cb: CallbackQuery, callback_data: PresetCB, store, state: FSMContext):
    data = await state.get_data()
    if callback_data.val < 0:
        await ask_here(cb, store, state,
                       texts.new_profile_traffic_other(data.get("name") or "", int(data.get("limit") or 0)), "main")
        await cb.answer()
        return
    await _traffic_chosen(cb.message, store, state, data, int(callback_data.val), via_cb=cb)


async def _traffic_chosen(message: Message, store, state: FSMContext, data: dict, gb_value: int,
                          via_cb: CallbackQuery | None = None) -> None:
    await state.update_data(traffic_gb=gb_value)
    name, limit = data.get("name") or "", int(data.get("limit") or 0)
    text = texts.new_profile_period(name, limit, gb_value)
    markup = kb.period_kb("create")
    if via_cb is not None:
        await edit(via_cb, text, markup)
        await via_cb.answer()
        return
    await cleanup_content(message.bot, store, message.chat.id)
    await send_menu(message, store, text, markup)


@router.message(CreateClient.traffic)
async def add_client_traffic(message: Message, store, state: FSMContext):
    raw = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    gb_value = parse_uint(raw, 0, TRAFFIC_GB_MAX)
    if gb_value is None:
        await reask(message, store, state, texts.NUMBER_BAD_TRAFFIC)
        return
    await _traffic_chosen(message, store, state, await state.get_data(), gb_value)


__all__ = ["_devs_chosen", "_traffic_chosen", "add_client_devs_preset", "add_client_limit", "add_client_name",
           "add_client_start", "add_client_traffic", "add_client_traffic_preset"]
