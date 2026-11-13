"""gwlan.py — «🔀 VPN-транзит» бота шлюза над клиентом агента: экран со своими списками, домены в
туннель и напрямую, «➖ домен», «🛜 Настройка роутера».

Правка своих списков — действие `gw.lan_domains` (разбор и отказы по каждому домену — у скрипта),
затем сверка и отправка серверу — `gw.own_sync` (хвост итога — только когда он правда). Порядок —
прежнего экрана: при добавлении экран с новым доменом читается до сверки, при удалении — после неё.
Доменов за одно сообщение — не больше предела договора: больше — переспрос до вызова (диалог
открыт — пришлют частями).
"""
from __future__ import annotations

import re
import socket
from typing import Any

from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.gw.model import DOMAINS_MAX
from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.callbacks import GwCB
from awgbot.bot.handlers.common import ask_here, ask_tracked, call, cleanup_content, edit_nav, reask, send_menu
from awgbot.bot.inputs import parse_uint
from awgbot.bot.screens import gwbot, with_note
from awgbot.bot.states import GatewayTransitDomain

from ._router import router

# Доменов за одно сообщение — потолок канона (больше в списках всё равно не
# бывает): скрипт awg-lan-domain.sh разбирает адреса каждого (dig до 3 с, по
# шестнадцать разом) — 500 укладываются в его таймаут и при мёртвом резолвере
LAN_DOMAINS_MAX = DOMAINS_MAX


async def _sync_tail(agent: Any, ok: bool) -> str:
    """После правки списка: сверка и отправка серверу сразу; хвост итога — куда уйдёт правка
    (решает агент по сверке файлов, а не по словам вывода скрипта); правка не прошла — хвоста нет."""
    if not ok:
        return ""
    return str(await agent.gw.own_sync())


@router.callback_query(GwCB.filter(F.action.in_({"lan", "lan_list"})))
async def gw_transit(cb: CallbackQuery, state: FSMContext, agent, store):
    await state.clear()
    # сообщение под кнопкой — экран, а не служебное: приглашение к вводу
    # (ask_here) записало его в служебные, уборка снесла бы живое меню
    await cleanup_content(cb.message.bot, store, cb.message.chat.id, keep=cb.message.message_id)
    await edit_nav(cb, store, *await gwbot.transit_parts(agent, cb.message.bot, cb.message.chat.id))
    await cb.answer()


@router.callback_query(GwCB.filter(F.action.in_({"lan_add", "lan_ru"})))
async def gw_transit_ask(cb: CallbackQuery, callback_data: GwCB, state: FSMContext, store):
    kind = callback_data.action.split("_", 1)[1]
    await state.set_state(GatewayTransitDomain.value)
    await state.update_data(kind=kind)
    await ask_here(cb, store, state, texts.gateway_transit_ask_domain(kind), "set_lan")
    await cb.answer()


@router.message(GatewayTransitDomain.value)
async def gw_transit_domain_received(message: Message, state: FSMContext, agent, store):
    kind = (await state.get_data()).get("kind") or "add"
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    # как у пользователя: пробел, перенос строки, запятая или точка с запятой
    domains = [t for t in re.split(r"[\s,;]+", message.text or "") if t]
    if not domains:
        await reask(message, store, state, "⚠️ Пришли хотя бы один домен")
        return
    if len(domains) > LAN_DOMAINS_MAX:
        # потолок — до вызова скрипта: иначе списки применялись бы наполовину,
        # а скрипт убивался по таймауту агента; диалог открыт — пришлют частями
        await reask(message, store, state, texts.gateway_transit_too_many(len(domains), LAN_DOMAINS_MAX))
        return
    await state.clear()
    res = await agent.gw.lan_domains(kind, domains)
    ok, out = bool(res.ok), str(res.out)
    await cleanup_content(message.bot, store, message.chat.id)
    # итог — первыми строками экрана, с новым доменом уже в кнопках
    text, markup = await gwbot.transit_parts(agent, message.bot, message.chat.id)
    sync = await _sync_tail(agent, ok)
    budget = ui.note_budget(text)
    from awgbot.bot.texts.gateway import transit as tt
    link = None
    if tt.transit_result_cut(ok, out, budget=budget, cmd=kind):
        # итог не влез в экран — строки снимком (при сводке — только пропущенные), хвост — ссылкой на него
        from awgbot.bot.lists.snapshot import snap_param_sync
        name = await gwbot.bot_name(message.bot)
        param = await call(snap_param_sync, store, name, message.chat.id, "admin", tt.transit_result_title(kind, out),
                           tt.transit_result_rows(ok, out, kind), GwCB(action="lan").pack())
        if param:
            link = (name, param)
    note = texts.gateway_transit_result(ok, out, sync, budget=budget, domains=domains, cmd=kind, link=link)
    await send_menu(message, store, with_note(text, note), markup)


@router.callback_query(GwCB.filter(F.action.in_({"lan_rm", "lan_rm!"})))
async def gw_transit_remove(cb: CallbackQuery, callback_data: GwCB, agent, store):
    """«➖ домен» — сразу, без подтверждения: всплывашка с итогом («Убран на всех шлюзах» при общих
    списках); скрипт ответил дольше, чем Telegram держит нажатие, — итог сообщением. Номер — по
    отсортированному списку; список успел измениться — переспрос, не чужой домен."""
    items = kb.lan_own_sorted(await gwbot.own_items(agent))
    num, _dot, tag = (callback_data.val or "").partition(".")
    idx = parse_uint(num)
    if idx is None or idx >= len(items) or tag != kb.lan_own_tag(*items[idx]):   # без метки — не наша кнопка
        await cb.answer(ui.Toast.list_changed, show_alert=True)
        await edit_nav(cb, store, *await gwbot.transit_parts(agent, cb.message.bot, cb.message.chat.id))
        return
    _kind, dom = items[idx]
    res = await agent.gw.lan_domains("del", [dom])
    ok, out = bool(res.ok), str(res.out)
    tail = await _sync_tail(agent, ok)
    try:
        if ok:
            await cb.answer(texts.gateway_transit_removed_toast(dom, sync=tail))
        else:
            await cb.answer(ui.toast(texts.gateway_transit_result(ok, out, tail, domains=[dom], cmd="del"), html=True),
                            show_alert=True)
    except TelegramBadRequest:
        await ask_tracked(cb.message, store, texts.gateway_transit_result(ok, out, tail, domains=[dom], cmd="del"))
    await edit_nav(cb, store, *await gwbot.transit_parts(agent, cb.message.bot, cb.message.chat.id))


@router.callback_query(GwCB.filter(F.action == "lan_router"))
async def gw_transit_router(cb: CallbackQuery, callback_data: GwCB, agent, store):
    """Настройка роутера вкладками — тот же текст, что у бота сервера, с подсетью и настоящим
    адресом этого шлюза."""
    router_, link = await agent.batch(agent.gw.router.call(), agent.gw.link.call())
    tab = callback_data.val if callback_data.val in ("mt", "ow") else "mt"
    await edit_nav(cb, store,
                   texts.gateway_router_text(link.slot_name or socket.gethostname(), router_.net, router_.addr, tab=tab),
                   kb.gateway_transit_router_kb(tab))
    await cb.answer()


__all__ = ["LAN_DOMAINS_MAX", "gw_transit", "gw_transit_ask", "gw_transit_domain_received", "gw_transit_remove",
           "gw_transit_router"]
