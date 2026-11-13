"""
handlers/admin/blocks.py — ручные блокировки (админ): устройство и профиль.

Один экран на блокировку: «🔒 Блокировка профиля Ксюша» с тумблерами
«⏸️ Пауза: вкл» (подписка со сроком; пауза — до снятия блокировки) и
«✅ Уведомить» / «☑️ Не уведомлять», затем «✖️ Отмена» и «🔒 Заблокировать»;
у устройства — тот же экран без паузы. Состояние тумблеров — в колбэках
(kind, days), не в FSM. Снятие: одна ручная причина — сразу; несколько —
«🔓 Разблокировка …» с выбором причины.
"""

from __future__ import annotations

from awgbot.bot import keyboards as kb
from awgbot.bot import ui
from awgbot.bot import texts
from aiogram import F
from aiogram.types import CallbackQuery

from awgbot.bot.callbacks import BlockCB
from awgbot.bot.handlers.common import call, edit
from awgbot.bot.notifier import send_notifications
from awgbot.bot.handlers.admin.clients import _show_client_card
from awgbot.bot.handlers.admin.devices import device_card_parts
from awgbot.bot.handlers.admin.panel import _bot

# роутер и первый экран («🔒 Блокировка …», над агентом) — blockmenu.py; здесь — запись и снятие
from awgbot.bot.handlers.admin.blockmenu import router, admin_block_menu

from awgbot.agent.blocks import DeviceBlock as DeviceBlock, ClientBlock as ClientBlock

_KIND_TO_DEV = {"silent": DeviceBlock.ADMIN_SILENT, "notified": DeviceBlock.ADMIN_NOTIFIED,
                "user": DeviceBlock.USER}
_KIND_TO_CLI = {"silent": ClientBlock.ADMIN_SILENT, "notified": ClientBlock.ADMIN_NOTIFIED,
                "user": ClientBlock.USER}


async def _rerender_after_block(cb, services, target: str, ref: int):
    if target == "cli":
        await _show_client_card(cb, services, ref, answer=False)   # всплывашку даёт вызывающий
    else:
        dev = await call(services.db.get_device, ref)
        if dev:
            await edit(cb, *await device_card_parts(services, dev))


async def _owner_name(services, dev) -> str:
    oc = await call(services.db.get_client, dev.client_id)
    return oc.name if oc is not None and not oc.is_service else ""


@router.callback_query(BlockCB.filter(F.action == "menu_unblock"))
async def admin_unblock_menu(cb: CallbackQuery, callback_data: BlockCB, services):
    """Одна ручная причина — снять сразу; несколько — выбор."""
    target, ref = callback_data.target, callback_data.ref
    if target == "cli":
        obj = await call(services.db.get_client, ref)
        kind_map = {k: v for k, v in _KIND_TO_CLI.items() if k != "user"}   # профиль сам себя не блокирует
    else:
        obj = await call(services.db.get_device, ref)
        kind_map = _KIND_TO_DEV
    if obj is None:
        await cb.answer("Не найдено", show_alert=True)
        return
    mask = int(obj.block_reason)
    active_kinds = [k for k, bit in kind_map.items() if mask & int(bit)]
    owner = "" if target == "cli" else await _owner_name(services, obj)
    if len(active_kinds) <= 1:
        kind = active_kinds[0] if active_kinds else "all"
        await _do_unblock(cb, services, target, ref, kind)
        await cb.answer(ui.toast(texts.unblocked_toast(obj.name, profile=target == "cli", owner=owner)))
        return
    # владелец ссылкой — как на экране блокировки того же устройства
    oc = None if target == "cli" else await call(services.db.get_client, obj.client_id)
    link = texts.profile_link(oc, _bot(services)) if oc is not None and not oc.is_service else ""
    await edit(cb, texts.unblock_ask(obj.name, profile=target == "cli", owner=link),
               kb.block_unblock_reasons(target, ref, mask))
    await cb.answer()


@router.callback_query(BlockCB.filter(F.action == "block"))
async def admin_block_do(cb: CallbackQuery, callback_data: BlockCB, services):
    notify = callback_data.kind == "notified"
    pd = callback_data.days
    pause_days = None if pd < 0 else pd         # -1 = без приостановки, 0 = до снятия
    if callback_data.target == "cli":
        bit = _KIND_TO_CLI["notified" if notify else "silent"]
        notes = await call(services.block_client_manual, callback_data.ref, bit, notify, pause_days)
        obj = await call(services.db.get_client, callback_data.ref)
    else:
        bit = _KIND_TO_DEV["notified" if notify else "silent"]
        notes = await call(services.block_device_manual, callback_data.ref, bit, notify,
                           actor_tg=cb.from_user.id)
        obj = await call(services.db.get_device, callback_data.ref)
    owner = ""
    if callback_data.target != "cli" and obj is not None:
        owner = await _owner_name(services, obj)
    await send_notifications(cb.bot, notes)
    await _rerender_after_block(cb, services, callback_data.target, callback_data.ref)
    await cb.answer(ui.toast(texts.blocked_toast(obj.name if obj else "", silent=not notify,
                                                 profile=callback_data.target == "cli", owner=owner)))


async def _do_unblock(cb, services, target: str, ref: int, kind: str):
    kinds = ["silent", "notified", "user"] if kind == "all" else [kind]
    notes = []
    if target == "cli":
        obj = await call(services.db.get_client, ref)
        mask = int(obj.block_reason) if obj else 0
        for k in kinds:
            bit = _KIND_TO_CLI.get(k)
            if bit is None or not (mask & int(bit)):
                continue
            notes += await call(services.unblock_client_manual, ref, bit, k != "silent")
    else:
        obj = await call(services.db.get_device, ref)
        mask = int(obj.block_reason) if obj else 0
        for k in kinds:
            bit = _KIND_TO_DEV.get(k)
            if bit is None or not (mask & int(bit)):
                continue
            notes += await call(services.unblock_device_manual, ref, bit, k != "silent",
                                actor_tg=cb.from_user.id)
    await send_notifications(cb.bot, notes)
    await _rerender_after_block(cb, services, target, ref)


@router.callback_query(BlockCB.filter(F.action == "unblock"))
async def admin_unblock_do(cb: CallbackQuery, callback_data: BlockCB, services):
    target, ref = callback_data.target, callback_data.ref
    obj = await call(services.db.get_client if target == "cli" else services.db.get_device, ref)
    owner = "" if target == "cli" or obj is None else await _owner_name(services, obj)
    await _do_unblock(cb, services, target, ref, callback_data.kind)
    await cb.answer(ui.toast(texts.unblocked_toast(obj.name if obj else "", profile=target == "cli", owner=owner)))


@router.callback_query(BlockCB.filter(F.action == "cancel"))
async def admin_block_cancel(cb: CallbackQuery, callback_data: BlockCB, services):
    await _rerender_after_block(cb, services, callback_data.target, callback_data.ref)
    await cb.answer()


__all__ = ["router", "admin_block_menu", "admin_unblock_menu", "admin_block_do", "admin_unblock_do",
           "admin_block_cancel"]
