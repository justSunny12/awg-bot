"""
handlers/admin/blocks.py — ручные блокировки (админ): устройство и профиль — над клиентом агента.

Один экран на блокировку: «🔒 Блокировка профиля Ксюша» с тумблерами
«⏸️ Пауза: вкл» (подписка со сроком; пауза — до снятия блокировки) и
«✅ Уведомить» / «☑️ Не уведомлять», затем «✖️ Отмена» и «🔒 Заблокировать»;
у устройства — тот же экран без паузы. Состояние тумблеров — в колбэках
(kind, days), не в FSM. Снятие: одна ручная причина — сразу; несколько —
«🔓 Разблокировка …» с выбором причины.

Блокировка и снятие — операции модуля блокировок от `telegram:<номер>` под ключом нажатия; слова
людям (владельцу, держателям) выпускает он сам. Снятие ручной причины с профиля на приостановке
администратора — две операции в прежнем порядке: сначала снятие приостановки администратором (держателям —
«доступ снова активен»), затем снятие причины. Профиля или устройства не стало между экраном и нажатием —
действие молча ничего не делает, как прежде; устройство в слоте шлюза — отказ словами.
"""

from __future__ import annotations

from aiogram import F
from aiogram.types import CallbackQuery

from awgbot.agent.blocks.model import BITS, ManualDevice, ManualProfile, mask_of
from awgbot.bot import texts, ui
from awgbot.bot import keyboards as kb
from awgbot.bot.callbacks import BlockCB
from awgbot.bot.errors import spoken
from awgbot.bot.handlers.common import edit
from awgbot.bot.handlers.admin.clients.cards import show_card
from awgbot.bot.handlers.admin.devcards import card_screen
from awgbot.bot.screens import profiles as pf
from awgbot.proto.errors import ApiError

# роутер и первый экран («🔒 Блокировка …», над агентом) — blockmenu.py; здесь — запись и снятие
from awgbot.bot.handlers.admin.blockmenu import router, admin_block_menu

_KIND_TO_DEV: dict[str, ManualDevice] = {"silent": "admin_silent", "notified": "admin_notified", "user": "user"}
_KIND_TO_CLI: dict[str, ManualProfile] = {"silent": "admin_silent", "notified": "admin_notified"}
_ADMIN_PAUSES = ("admin_fixed", "admin_open")


def _swallowed(e: ApiError) -> bool:
    """Отказ, после которого прежнее действие молча ничего не делало: цели нет (или профиль
    администратора) — `failed` с причиной."""
    return e.name == "failed" and e.data.get("why") is not None


async def _rerender_after_block(cb, agent, target: str, ref: int):
    if target == "cli":
        await show_card(cb, agent, ref, answer=False)    # всплывашку даёт вызывающий
        return
    parts = await card_screen(cb, agent, ref)
    if parts is not None:
        await edit(cb, *parts)


async def _target(agent, target: str, ref: int):
    """(имя, маска причин, владелец устройства или None) цели; цели нет — `None`."""
    if target == "cli":
        found = await pf.profile(agent, ref)
        return None if found is None else (found.name, int(found.block_reason), None)
    got = await pf.device_owner(agent, ref)
    if got is None:
        return None
    dev, owner = got
    return dev.name, mask_of(list(dev.blocked)), owner


@router.callback_query(BlockCB.filter(F.action == "menu_unblock"))
async def admin_unblock_menu(cb: CallbackQuery, callback_data: BlockCB, agent):
    """Одна ручная причина — снять сразу; несколько — выбор."""
    target, ref = callback_data.target, callback_data.ref
    found = await _target(agent, target, ref)
    if found is None:
        await cb.answer("Не найдено", show_alert=True)
        return
    name, mask, owner = found
    kind_map = _KIND_TO_CLI if target == "cli" else _KIND_TO_DEV    # профиль сам себя не блокирует
    active_kinds = [k for k, word in kind_map.items() if mask & BITS[word]]
    owner_name = owner.name if owner is not None else ""
    if len(active_kinds) <= 1:
        kind = active_kinds[0] if active_kinds else "all"
        await _do_unblock(cb, agent, target, ref, kind)
        await cb.answer(ui.toast(texts.unblocked_toast(name, profile=target == "cli", owner=owner_name)))
        return
    # владелец ссылкой — как на экране блокировки того же устройства
    link = texts.profile_link(owner, await pf.bot_name(cb.bot)) if owner is not None else ""
    await edit(cb, texts.unblock_ask(name, profile=target == "cli", owner=link),
               kb.block_unblock_reasons(target, ref, mask))
    await cb.answer()


@router.callback_query(BlockCB.filter(F.action == "block"))
async def admin_block_do(cb: CallbackQuery, callback_data: BlockCB, agent):
    notify = callback_data.kind == "notified"
    pd = callback_data.days
    pause_days = None if pd < 0 else pd         # -1 = без приостановки, 0 = до снятия
    word: ManualProfile = "admin_notified" if notify else "admin_silent"
    try:
        if callback_data.target == "cli":
            await agent.blocks.profile_block(callback_data.ref, word, notify=notify, pause=pause_days)
        else:
            await agent.blocks.device_block(callback_data.ref, word, notify=notify)
    except ApiError as e:
        if spoken(e):
            await cb.answer(ui.toast(e), show_alert=True)  # устройство в слоте шлюза
            return
        if not _swallowed(e):
            raise
    found = await _target(agent, callback_data.target, callback_data.ref)
    name, owner = (found[0], found[2]) if found is not None else ("", None)
    await _rerender_after_block(cb, agent, callback_data.target, callback_data.ref)
    await cb.answer(ui.toast(texts.blocked_toast(name, silent=not notify, profile=callback_data.target == "cli",
                                                 owner=owner.name if owner is not None else "")))


async def _do_unblock(cb, agent, target: str, ref: int, kind: str):
    kinds = ["silent", "notified", "user"] if kind == "all" else [kind]
    if target == "cli":
        found = await pf.profile(agent, ref)
        mask = int(found.block_reason) if found is not None else 0
        todo: list[ManualProfile] = [w for k in kinds if (w := _KIND_TO_CLI.get(k)) is not None and mask & BITS[w]]
        if todo and found is not None and found.pause_active_since and found.pause_mode in _ADMIN_PAUSES:
            # приостановку закрывает администратор до снятия причины: держателям о ней — свой текст
            # («снова активен» после паузы), а слово модуля блокировок его от снятия не отличает
            try:
                await agent.subscription.resume(ref, "admin")
            except ApiError as e:
                if e.name != "failed":
                    raise
        for w in todo:
            try:
                await agent.blocks.profile_unblock(ref, w, notify=w != "admin_silent")
            except ApiError as e:
                if not _swallowed(e):
                    raise
    else:
        got = await pf.device_owner(agent, ref)
        mask = mask_of(list(got[0].blocked)) if got is not None else 0
        for k in kinds:
            dw = _KIND_TO_DEV.get(k)
            if dw is None or not mask & BITS[dw]:
                continue
            try:
                await agent.blocks.device_unblock(ref, dw, notify=k != "silent")
            except ApiError as e:
                if not _swallowed(e):
                    raise
    await _rerender_after_block(cb, agent, target, ref)


@router.callback_query(BlockCB.filter(F.action == "unblock"))
async def admin_unblock_do(cb: CallbackQuery, callback_data: BlockCB, agent):
    target, ref = callback_data.target, callback_data.ref
    found = await _target(agent, target, ref)
    name, owner = (found[0], found[2]) if found is not None else ("", None)
    await _do_unblock(cb, agent, target, ref, callback_data.kind)
    await cb.answer(ui.toast(texts.unblocked_toast(name, profile=target == "cli",
                                                   owner=owner.name if owner is not None else "")))


@router.callback_query(BlockCB.filter(F.action == "cancel"))
async def admin_block_cancel(cb: CallbackQuery, callback_data: BlockCB, agent):
    await _rerender_after_block(cb, agent, callback_data.target, callback_data.ref)
    await cb.answer()


__all__ = ["router", "admin_block_menu", "admin_unblock_menu", "admin_block_do", "admin_unblock_do",
           "admin_block_cancel"]
