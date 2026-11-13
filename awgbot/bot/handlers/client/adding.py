"""adding.py — часть пакета client (см. __init__): добавление устройства (себе и другу) — над
клиентом агента.

Места и пределы — чтениями агента; новое устройство — действием агента под ключом события, устройство
для друга (имя, предел трафика, код передачи) — тоже одним: отказ любого его шага не оставляет
устройства без кода. Мест не осталось, пока человек вводил имя, — строка «Лимит исчерпан…»
экрана-контекста, как прежде; прочий отказ со словами — словами реестра отказов. Предел устройства
не выше предела профиля бот проверяет сам, до вызова.
"""
from __future__ import annotations

from typing import Any, Awaitable

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.callbacks import CancelCB, DeviceCB, PresetCB
from awgbot.bot.errors import error_line, spoken
from awgbot.bot.filters import RoleFilter
from awgbot.bot.inputs import DEVICE_NAME_MAX, TRAFFIC_GB_MAX, parse_uint
from awgbot.bot.handlers.common import ask_here, call, cleanup_content, drop_message, edit, reask, send_menu
from awgbot.bot.screens import bridge
from awgbot.bot.screens import devices as dv
from awgbot.bot.states import AddDevice
from awgbot.agent.devices.model import NO_SEAT
from awgbot.proto.errors import ApiError
from awgbot.render.textfmt.base import _BYTES_PER_GB
from .devices import _send_invite
from .main import router, ADD_FROM_DEVICES

ROLE = "client"


async def _quota(agent, pid: int) -> tuple[int, int]:
    """(занято, предел мест) — одной пачкой; 0 — без предела."""
    used, profile = await agent.batch(agent.devices.count.call(pid), agent.users.get.call(pid))
    return int(used), int(profile.device_limit)


async def _profile_limit(agent, pid: int) -> int:
    """Предел трафика профиля (байты, 0 — без предела) — подсказка и потолок предела устройства."""
    usage = await agent.traffic.month(pid)
    return int(usage.limit)


def _seats_gone(e: ApiError) -> bool:
    return e.name == "failed" and e.data.get("why") == NO_SEAT


# ── добавление устройства ────────────────────────────────────────────────────

@router.callback_query(DeviceCB.filter(F.action == "add"))
async def device_add_start(cb: CallbackQuery, callback_data: DeviceCB, agent, who, store, state: FSMContext):
    """«➕ Устройство»: приглашение ввода имени на месте экрана с
    переключателем «для друга». Кнопки нет, пока лимит исчерпан; кнопка
    старого образца — всплывашка."""
    pid = dv.profile_of(who)
    if pid is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    used, limit = await _quota(agent, pid)
    if limit != 0 and used >= limit:              # 0 = безлимит
        await cb.answer(texts.limit_exhausted_line(used, limit), show_alert=True)
        return
    ctx = "devices" if callback_data.device_id == ADD_FROM_DEVICES else "main"
    await state.set_state(AddDevice.name)
    await state.update_data(for_friend=False, ctx_kind=ctx, ctx_ref=0, used=used, limit=limit,
                            ask_msg=cb.message.message_id)
    await edit(cb, texts.add_device_prompt(used, limit, for_friend=False),
               kb.add_device_kb(for_friend=False, ctx_kind=ctx))
    await call(store.add_content_msg_id, cb.message.chat.id, cb.message.message_id)
    await cb.answer()


@router.callback_query(DeviceCB.filter(F.action.in_(("add_self", "add_friend"))), AddDevice.name)
async def device_add_for_whom(cb: CallbackQuery, callback_data: DeviceCB, state: FSMContext):
    """Переключатель «для кого» на приглашении: меняет текст и кнопку."""
    for_friend = callback_data.action == "add_friend"
    data = await state.get_data()
    await state.update_data(for_friend=for_friend)
    await edit(cb, texts.add_device_prompt(data.get("used", 0), data.get("limit", 0), for_friend=for_friend),
               kb.add_device_kb(for_friend=for_friend, ctx_kind=data.get("ctx_kind") or "main"))
    await cb.answer()


@router.callback_query(DeviceCB.filter(F.action.in_(("add_self", "add_friend"))))
async def device_add_for_whom_stale(cb: CallbackQuery, agent, who, store, state: FSMContext):
    """Переключатель без диалога (кнопка старого образца) — начать заново."""
    await device_add_start(cb, DeviceCB(action="add"), agent, who, store, state)


@router.message(AddDevice.name, RoleFilter("client"))
async def device_add_name(message: Message, agent, who, store, state: FSMContext):
    name = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    if not name:
        await reask(message, store, state, texts.NAME_EMPTY)
        return
    if len(name) > DEVICE_NAME_MAX:                   # договор длиннее не примет — переспросить словами
        await reask(message, store, state, texts.name_too_long(DEVICE_NAME_MAX))
        return
    data = await state.get_data()
    pid = dv.profile_of(who)
    if data.get("for_friend"):
        # другу — лимит пресетами не выше лимита профиля, затем приглашение
        await state.update_data(dev_name=name)
        await state.set_state(AddDevice.traffic)
        plimit = await _profile_limit(agent, pid) if pid is not None else 0
        await cleanup_content(message.bot, store, message.chat.id)
        await send_menu(message, store, texts.device_limit_prompt(name, plimit),
                        kb.client_device_limit_kb(0, plimit, CancelCB(kind=data.get("ctx_kind") or "main")))
        return
    await state.clear()
    await _create_own(message, agent, who, store, name)


async def _limit_note(agent, who) -> str:
    """«⚠️ Лимит исчерпан: чтобы добавить новое, удали N» — лимит кончился, пока
    человек вводил имя."""
    pid = dv.profile_of(who)
    used, limit = await _quota(agent, pid) if pid is not None else (0, 0)
    return "⚠️ " + (texts.limit_exhausted_line(used, limit) or "Лимит исчерпан")


async def _made(target: Message, agent, who, store, action: Awaitable[Any]) -> Any:
    """Исход действия, которое заводит устройство своего профиля; не вышло — экран-контекст с
    причиной и `None`."""
    try:
        return await action
    except ApiError as e:
        if _seats_gone(e):
            await bridge.back_to_context(target, store, {}, ROLE, note=await _limit_note(agent, who))
            return None
        if not spoken(e):
            raise
        await bridge.back_to_context(target, store, {}, ROLE, note=error_line(e))
        return None


async def _create_own(message: Message, agent, who, store, name: str) -> None:
    """Своё устройство: без вопроса о лимите (ставится в карточке), сразу
    экран с рядом выдачи. Конфиг нового устройства проверяется сразу, как у прежнего
    добавления: не собирается — причина вместо экрана нового устройства."""
    created = await _made(message, agent, who, store, agent.devices.add(dv.profile_of(who), name))
    if created is None:
        return
    cfg, usage = await agent.batch(agent.configs.of_device.call(created.id),
                                   agent.traffic.month.call(dv.profile_of(who)), partial=True)
    if isinstance(cfg, ApiError):
        if not spoken(cfg):
            raise cfg
        await bridge.back_to_context(message, store, {}, ROLE, note=error_line(cfg))
        return
    if isinstance(usage, ApiError):
        raise usage
    await cleanup_content(message.bot, store, message.chat.id)
    await send_menu(message, store, texts.device_created(name, int(usage.limit)),
                    kb.device_created_kb(created.id))


async def _create_for_friend(target: Message, agent, who, store, name: str, tlimit: int) -> None:
    lent = await _made(target, agent, who, store, agent.devices.add_handover(dv.profile_of(who), name, tlimit))
    if lent is None:
        return
    await cleanup_content(target.bot, store, target.chat.id)
    await _send_invite(target, store, lent.device.name, lent.issued.code)


@router.callback_query(PresetCB.filter((F.kind == "devlimit") & (F.ref == 0)), AddDevice.traffic)
async def device_add_limit_preset(cb: CallbackQuery, callback_data: PresetCB, agent, who, store,
                                  state: FSMContext):
    data = await state.get_data()
    name = data.get("dev_name") or ""
    pid = dv.profile_of(who)
    if callback_data.val < 0:
        plimit = await _profile_limit(agent, pid) if pid is not None else 0
        await state.set_state(AddDevice.traffic)
        await ask_here(cb, store, state, texts.device_limit_other_prompt(plimit),
                       data.get("ctx_kind") or "main")
        await cb.answer()
        return
    # Одноразовый маркер — до первого настоящего await (данные FSM в памяти,
    # чтение и запись не уступают цикл): повторный колбэк пресета, пришедший
    # параллельно, иначе создавал второе устройство
    if data.get("add_done"):
        await cb.answer(ui.Toast.stale, show_alert=True)
        return
    await state.update_data(add_done=True)
    plimit = await _profile_limit(agent, pid) if pid is not None else 0
    gb_value = int(callback_data.val)
    if plimit and gb_value * _BYTES_PER_GB > plimit:
        await state.update_data(add_done=False)        # другой пресет выбрать можно
        await cb.answer(texts.device_limit_over(plimit), show_alert=True)
        return
    await state.clear()
    await drop_message(cb, store)
    await _create_for_friend(cb.message, agent, who, store, name, gb_value * _BYTES_PER_GB)
    await cb.answer()


@router.message(AddDevice.traffic, RoleFilter("client"))
async def device_add_traffic(message: Message, agent, who, store, state: FSMContext):
    raw = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    gb_value = parse_uint(raw, 0, TRAFFIC_GB_MAX)
    if gb_value is None:
        await reask(message, store, state, texts.NUMBER_BAD)
        return
    pid = dv.profile_of(who)
    plimit = await _profile_limit(agent, pid) if pid is not None else 0
    if plimit and gb_value * _BYTES_PER_GB > plimit:
        await reask(message, store, state, texts.device_limit_over(plimit))
        return
    data = await state.get_data()
    name = data.get("dev_name")
    await state.clear()
    if not name:
        await bridge.back_to_context(message, store, data, ROLE)
        return
    await _create_for_friend(message, agent, who, store, name, gb_value * _BYTES_PER_GB)


__all__ = ["device_add_for_whom", "device_add_for_whom_stale", "device_add_limit_preset", "device_add_name",
           "device_add_start", "device_add_traffic", "_create_for_friend", "_create_own", "_limit_note"]
