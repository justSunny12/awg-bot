"""dns.py — «🌐 DNS-запись» (Т-Р16) над клиентом агента: провайдер циклом, токен (сообщение удаляется
сразу после приёма), проверка записи у провайдера и у авторитетного сервера.

Экран — чтение `reserve.dns` (без записи: свой адрес, найденный резолвом, запоминает ближайший резолв
с записью); провайдер, токен и проверка — действия модуля резерва от нажавшего. Вне события экран
рисует прежняя сборка (card.dns_screen)."""
from __future__ import annotations

import html

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot import ui
from awgbot.bot.callbacks import RsvCB
from awgbot.bot.errors import spoken
from awgbot.bot.handlers.asking import ask_next
from awgbot.bot.handlers.common import ask_tracked, cleanup_content, edit, send_menu
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.screens import reserve as rs
from awgbot.bot.states import ReserveDnsToken
from awgbot.bot.texts.reserve import section as st_t
from awgbot.proto.errors import ApiError

from .._router import router


async def _screen(agent) -> tuple[str, object]:
    return rs.dns_parts(await agent.reserve.dns())


@router.callback_query(RsvCB.filter(F.action == "dns"))
async def dns_open(cb: CallbackQuery, agent, state: FSMContext, **_):
    await state.clear()
    await edit(cb, *await _screen(agent))
    await cb.answer()


@router.callback_query(RsvCB.filter(F.action == "dns_prov"))
async def dns_provider(cb: CallbackQuery, agent, **_):
    try:
        await agent.reserve.dns_provider_next()
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast_cap(e), show_alert=True)
        return
    await edit(cb, *await _screen(agent))
    await cb.answer()


@router.callback_query(RsvCB.filter(F.action == "dns_token"))
async def dns_token_ask(cb: CallbackQuery, agent, state: FSMContext, **_):
    d = await agent.reserve.dns()
    if d.provider == "manual":
        await cb.answer("Провайдер «вручную» — токен не нужен", show_alert=True)
        return
    labels = d.name.split(".")
    zone = ".".join(labels[-3:]) if len(labels) >= 3 and len(labels[-2]) <= 3 else ".".join(labels[-2:])   # vpn.example.co.uk → example.co.uk
    await state.set_state(ReserveDnsToken.value)
    await edit(cb, st_t.dns_token_prompt(d.provider, zone), rkb.dns_token_prompt())
    await cb.answer()


@router.message(ReserveDnsToken.value, F.text)
async def dns_token_received(message: Message, agent, store, state: FSMContext):
    text = (message.text or "").strip()
    try:
        await message.delete()                            # токен в чате не держим
    except Exception:                                     # noqa: BLE001
        pass
    try:
        await agent.reserve.dns_token_put(text)
    except ApiError as e:
        if not spoken(e):
            raise
        await ask_next(message, store, state, f"⚠️ {ui.toast_cap(e)}", rkb.dns_token_prompt())
        return
    await state.clear()
    await cleanup_content(message.bot, store, message.chat.id)
    res = await agent.reserve.dns_check()
    text_r, markup = await _screen(agent)
    await ask_tracked(message, store, ("✅ " if res.ok else "⚠️ ") + html.escape(res.text, quote=False))
    await send_menu(message, store, text_r, markup)   # прежнее меню (приглашение к вводу) гаснет


@router.callback_query(RsvCB.filter(F.action == "dns_check"))
async def dns_check(cb: CallbackQuery, agent, **_):
    res = await agent.reserve.dns_check()
    await edit(cb, *await _screen(agent))
    await cb.answer(("✅ " if res.ok else "⚠️ ") + res.text[:180], show_alert=not res.ok)


__all__ = ["dns_check", "dns_open", "dns_provider", "dns_token_ask", "dns_token_received"]
