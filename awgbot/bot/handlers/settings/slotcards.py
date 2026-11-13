"""slotcards.py — карточка слота шлюза и её действия над клиентом агента: карточка, «✏️ Изменить»,
имя и подпись, «⭐ По умолчанию», пинг, переключение трафика, VPN-транзит и «🛜 Роутер», локальные
подсети, «SMB в туннеле». Снятие слота — slotremove.py (то же устройство, свой файл по размеру).

Карточка — одно чтение модуля слотов (`slots.card`: она досчитывает документ слота и в пачку не
идёт), вид — словарём прежней сборки (bot/screens/slots), тексты и клавиатуры прежние; имя бота для
ссылок — у самого бота (`bot.me()`, бот — из данных события: реестр экранов зовёт карточку без него). Подпись,
предпочтительный слот, тумблер «SMB в туннеле», VPN-транзит, подсети, замер пинга и снятие слота —
операции агента под ключом нажатия (сообщения); отказ со словами — словами реестра отказов
(bot/texts/refusals/slots.py), без слов — наверх. Строка набора обновлений карточки — чтение модуля
обновлений (`updates.fleet_card`, bot/screens/fleet), экран «🛰 Шлюзы», куда возвращают SMB,
переключение и снятие, — чтениями агента (bot/screens/gateways). Переключение трафика на слот —
операция модуля маршрутизации (`routing.switch`).

Обработчики регистрируются импортом из slots.py на прежнем месте роутера настроек: фильтры не
пересекаются с соседними, порядок проверки прежний.
"""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.agent.refusal import op_of
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.errors import error_line, spoken
from awgbot.bot.handlers.common import (ask_here, call, cleanup_content, edit, reask, send_menu)
from awgbot.bot.screens import bridge, with_note
from awgbot.bot.screens import fleet as fleetview
from awgbot.bot.screens import gateways as gws
from awgbot.bot.screens import slots as sc
from awgbot.bot.screens.profiles import bot_name
from awgbot.bot.states import EditDeviceName, GatewayLabel, GatewayLanSubnets
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals.slots import SMB_BLOCKED, lan_why
from awgbot.proto.errors import ApiError

from ._router import router
from .render import card_kb

ROLE = "admin"


# ── состояние слота ──────────────────────────────────────────────────────────

async def _ping(agent, slot: int) -> int | None:
    """Замер пинга с сервера до шлюза сейчас (успех помнится сутки, отказ — недолго); слот сняли
    между чтением и замером — замера нет."""
    try:
        ms: int | None = await agent.slots.ping(int(slot))
    except ApiError as e:
        if sc.gone(e):
            return None
        raise
    return ms


async def state_of(agent, slot: int, *, lazy_ping: bool = True) -> dict | None:
    """Состояние карточки слота словарём прежней сборки; слота нет — `None`. `lazy_ping` — замерить
    пинг, если замера нет в памяти и недавний не отказал (как при первом открытии карточки)."""
    found = await sc.card(agent, slot)
    if found is None:
        return None
    ms = await _ping(agent, slot) if lazy_ping and sc.lazy_ping(found) else None
    return sc.card_state(found, bot=await bot_name(bridge.get("bot")), fleet=await fleetview.card_line(agent, slot),
                         ping_ms=ms)


async def _state(cb: CallbackQuery, agent, slot: int, *, lazy_ping: bool = True) -> dict | None:
    """То же для кнопки: слота нет — всплывашка «такого шлюза нет», `None`."""
    st = await state_of(agent, slot, lazy_ping=lazy_ping)
    if st is None:
        await cb.answer(ui.toast(texts.GATEWAY_GONE), show_alert=True)
    return st


async def card_screen(agent, slot: int, chat_id: int | None = None):
    """(текст, клавиатура) карточки слота по ссылке; слот снят — экран «слот снят»."""
    st = await state_of(agent, slot)
    if st is None:
        return "🛰 Выбранный шлюз снят", kb.settings_back("rt")
    return texts.gateway_card_text(st, st["states"]), card_kb(st, chat_id)


async def edit_screen(agent, slot: int):
    """(текст, клавиатура) «✏️ Изменить» слота — для реестра экранов; слота нет — `None`."""
    st = await state_of(agent, slot, lazy_ping=False)
    if st is None:
        return None
    return texts.gateway_edit_text(st), kb.gateway_edit_kb(st, two_slots=len(st["states"]) > 1)


async def _render_card(cb: CallbackQuery, agent, slot: int) -> bool:
    """False — слота нет, alert уже дан (второй ответ его бы перекрыл)."""
    st = await _state(cb, agent, slot)
    if st is None:
        return False
    await edit(cb, texts.gateway_card_text(st, st["states"]), card_kb(st, cb.message.chat.id))
    return True


async def list_screen(agent, chat_id: int) -> tuple[str, object]:
    """(текст, клавиатура) экрана «🛰 Шлюзы», куда возвращают SMB, переключение и снятие; страница
    списка слотов — чата `chat_id`, как у того же экрана с главной."""
    return await gws.screen(agent, chat_id=chat_id, bot_username=bridge.bot_username())


async def _render_list(cb: CallbackQuery, agent) -> None:
    await edit(cb, *await list_screen(agent, cb.message.chat.id))


def _said(e: ApiError) -> str:
    """Слова отказа агента как есть (без разметки и обрезки) — так прежде шёл текст исключения."""
    found = refusals.said(e.name, e.data, op_of(e))
    return found.text if found is not None else ""


async def _exists(cb: CallbackQuery, agent, slot: int) -> bool:
    """Слот есть; нет — всплывашка «такого шлюза нет»."""
    if await sc.slot_of(agent, slot) is None:
        await cb.answer(texts.GATEWAY_GONE, show_alert=True)
        return False
    return True


# ── карточка ─────────────────────────────────────────────────────────────────

@router.callback_query(GwSlotCB.filter(F.action == "card"))
async def gw_slot_card(cb: CallbackQuery, callback_data: GwSlotCB, agent, state: FSMContext):
    await state.clear()
    if await _render_card(cb, agent, callback_data.slot):
        await cb.answer()


@router.callback_query(GwSlotCB.filter(F.action == "smb_ask"))
async def gw_slot_smb_ask(cb: CallbackQuery, agent):
    """«🗂 SMB в туннеле»: диалог на месте списка; включить без резолвера
    админа или файервола нельзя — всплывашка с причиной, не диалог."""
    got = await agent.slots.smb_tunnel()
    on = not got.on
    if on and got.blocked:                                # отказ — до диалога
        await cb.answer(ui.toast(SMB_BLOCKED[got.blocked]), show_alert=True)
        return
    await edit(cb, texts.gateway_smb_ask(on), kb.gateway_smb_confirm(on))
    await cb.answer()


@router.callback_query(GwSlotCB.filter(F.action == "smb_yes"))
async def gw_slot_smb_yes(cb: CallbackQuery, callback_data: GwSlotCB, agent):
    on = callback_data.val == "1"
    if on == (await agent.slots.smb_tunnel()).on:
        await cb.answer(texts.already_state(on))          # старый диалог: цель уже стоит
        await _render_list(cb, agent)
        return
    await cb.answer()                                     # скрипт резолвера админа идёт секунды
    try:
        ok = await agent.slots.smb_tunnel_put(on)
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.message.answer(ui.fail("SMB в туннеле не переключён", _said(e)))
        await _render_list(cb, agent)
        return
    note = (texts.SMB_TUNNEL_ON if on else texts.SMB_TUNNEL_OFF) if ok else texts.smb_tunnel_records_failed(on)
    text, markup = await list_screen(agent, cb.message.chat.id)
    await edit(cb, with_note(text, note), markup)


@router.callback_query(GwSlotCB.filter(F.action == "edit"))
async def gw_slot_edit(cb: CallbackQuery, callback_data: GwSlotCB, agent, state: FSMContext):
    await state.clear()
    st = await _state(cb, agent, callback_data.slot, lazy_ping=False)
    if st is None:
        return
    await edit(cb, texts.gateway_edit_text(st), kb.gateway_edit_kb(st, two_slots=len(st["states"]) > 1))
    await cb.answer()


@router.callback_query(GwSlotCB.filter(F.action == "pref"))
async def gw_slot_pref(cb: CallbackQuery, callback_data: GwSlotCB, agent):
    """Галочка на месте: у ☑️ — перенести на этот слот, у ✅ — снять вовсе."""
    gw = await sc.slot_of(agent, callback_data.slot)
    if gw is None:
        await cb.answer(texts.GATEWAY_GONE, show_alert=True)
        return
    try:
        await agent.slots.prefer(None if gw.preferred else gw.id)
    except ApiError as e:                         # слот удалили между нажатием и записью
        if not spoken(e):
            raise
        await cb.answer(ui.toast(e), show_alert=True)
        return
    st = await _state(cb, agent, gw.id, lazy_ping=False)
    if st is None:
        return
    await edit(cb, texts.gateway_edit_text(st), kb.gateway_edit_kb(st, two_slots=len(st["states"]) > 1))
    dev = st.get("device")
    # ⭐ снята — холодный старт оставляет трафик на последнем активном (routing_cold_start)
    await cb.answer(ui.toast("⭐ Снято: при холодном старте трафик останется на последнем активном шлюзе"
                             if gw.preferred else
                             f"⭐ {dev.name if dev else 'Этот шлюз'} — по умолчанию при холодном старте"))


@router.callback_query(GwSlotCB.filter(F.action == "ping"))
async def gw_slot_ping(cb: CallbackQuery, callback_data: GwSlotCB, agent):
    """Замер сейчас; на месте — карточка слота: кнопка «📡 Пинг» есть только на
    ней (карточка устройства-шлюза со слотом и есть карточка слота,
    device_card_parts; без слота пинга нет). Экран по тексту не узнаём."""
    if not await _exists(cb, agent, callback_data.slot):
        return
    ms = await _ping(agent, callback_data.slot)
    st = await _state(cb, agent, callback_data.slot, lazy_ping=False)
    if st is None:
        return
    st["ping_ms"] = ms
    await edit(cb, texts.gateway_card_text(st, st["states"]), card_kb(st, cb.message.chat.id))
    await cb.answer(texts.ping_line(ms).replace("<code>", "").replace("</code>", "") if ms is not None
                    else f"Шлюз {st['display']} не отвечает", show_alert=ms is None)


# ── переключение трафика ─────────────────────────────────────────────────────

@router.callback_query(GwSlotCB.filter(F.action == "switch_ask"))
async def gw_slot_switch_ask(cb: CallbackQuery, callback_data: GwSlotCB, agent):
    st = await _state(cb, agent, callback_data.slot, lazy_ping=False)
    if st is None:
        return
    if st.get("active"):
        await cb.answer("Трафик уже идёт через этот шлюз")
        return
    current = next((x for x in st["states"] if x.get("active")), None)
    healthy = bool(st.get("link_ok"))
    await edit(cb, texts.gateway_switch_ask(st, current, healthy),
               kb.gateway_switch_confirm(st["gateway"].id, healthy, from_list=callback_data.val == "l"))
    await cb.answer()


@router.callback_query(GwSlotCB.filter(F.action == "switch_yes"))
async def gw_slot_switch_yes(cb: CallbackQuery, callback_data: GwSlotCB, agent):
    """Переключение трафика рукой — операцией маршрутизации `routing.switch`; слот уже несёт
    трафик — ничего не меняется, отказ со словами (замок занят автоматом, слота нет) — всплывашкой."""
    slot = int(callback_data.slot)
    try:
        await agent.routing.switch(slot)
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast(e), show_alert=True)
        return
    if callback_data.val == "l":
        await _render_list(cb, agent)
    elif not await _render_card(cb, agent, slot):
        return                                    # слота уже нет — alert дан
    st = await _state(cb, agent, slot, lazy_ping=False)
    if st is None:
        return
    await cb.answer(ui.toast(f"Трафик идёт через {st['display']}".replace("«", "").replace("»", "")))


# ── VPN-транзит и роутер ─────────────────────────────────────────────────────

@router.callback_query(GwSlotCB.filter(F.action == "lan_ask"))
async def gw_slot_lan_ask(cb: CallbackQuery, callback_data: GwSlotCB, agent):
    """«🔀 VPN-транзит»: диалог на месте карточки.
    Без локальной подсети включать нечего — alert, не диалог."""
    st = await _state(cb, agent, callback_data.slot, lazy_ping=False)
    if st is None:
        return
    gw = st["gateway"]
    on = not gw.lan_mode
    if on and not gw.lan_subnets:
        await cb.answer(texts.GATEWAY_LAN_NO_SUBNET, show_alert=True)
        return
    resolver = str(await agent.slots.resolver(gw.id) or "") if on else ""
    await edit(cb, texts.gateway_lan_ask(st, on, resolver), kb.gateway_lan_confirm(gw.id, on))
    await cb.answer()


@router.callback_query(GwSlotCB.filter(F.action == "lan_yes"))
async def gw_slot_lan_yes(cb: CallbackQuery, callback_data: GwSlotCB, agent):
    st = await _state(cb, agent, callback_data.slot, lazy_ping=False)
    if st is None:
        return
    on = (callback_data.val == "1") if callback_data.val in ("0", "1") else not st["gateway"].lan_mode
    if on == bool(st["gateway"].lan_mode):
        await cb.answer(texts.already_state(on))
        await _render_card(cb, agent, callback_data.slot)
        return
    try:
        await agent.slots.lan_mode(callback_data.slot, on)
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast(e), show_alert=True)
        return
    if on:
        # диалог обещал: после включения — что настроить на роутере
        fresh = await _state(cb, agent, callback_data.slot, lazy_ping=False)
        if fresh is not None:
            await _show_router(cb, fresh, "mt")
    else:
        await _render_card(cb, agent, callback_data.slot)
    # режим и подсети соседей других слотов с VPN-транзитом везёт документ
    # конфигурации; агент, который его не принимает, сначала обновить
    tail = ("агент шлюза устарел и настройки по каналу конфигурации не принимает — обнови агента шлюза"
            if (st.get("channel") or {}).get("outdated") else "применится автоматически по каналу конфигурации")
    await cb.answer(ui.toast(("VPN-транзит включён: " if on else "VPN-транзит выключен: ") + tail), show_alert=True)


async def _show_router(cb: CallbackQuery, st: dict, tab: str) -> None:
    """«🛜 Настройка роутера» слота: адрес шлюза в локальной сети — из снимка
    канала конфигурации (lan_addr), пока его нет — плейсхолдер с подсказкой."""
    gw = st["gateway"]
    dev = st.get("device")
    title = (dev.name if dev is not None else f"шлюз {gw.id}") + (f" ({gw.label})" if gw.label else "")
    addr = str((st.get("channel") or {}).get("lan_addr") or "")
    await edit(cb, texts.gateway_router_text(title, gw.lan_subnets[0] if gw.lan_subnets else "", addr, tab=tab,
                                             no_bot=bool(st.get("no_bot"))),
               kb.gateway_router_kb(gw.id, tab))


@router.callback_query(GwSlotCB.filter(F.action == "router"))
async def gw_slot_router(cb: CallbackQuery, callback_data: GwSlotCB, agent):
    st = await _state(cb, agent, callback_data.slot, lazy_ping=False)
    if st is None:
        return
    await _show_router(cb, st, callback_data.val or "mt")
    await cb.answer()


# ── локальные подсети ────────────────────────────────────────────────────────

@router.callback_query(GwSlotCB.filter(F.action == "lan_nets"))
async def gw_slot_lan(cb: CallbackQuery, callback_data: GwSlotCB, agent, store, state: FSMContext):
    st = await _state(cb, agent, callback_data.slot, lazy_ping=False)
    if st is None:
        return
    await state.set_state(GatewayLanSubnets.value)
    await state.update_data(gw_slot=st["gateway"].id)
    # приглашение — в служебные (ask_here): после ответа оно отслужило и
    # убирается вместе с вводом; «✖️ Отмена» возвращает карточку слота на место
    await ask_here(cb, store, state, texts.gateway_lan_text(st), "gw", st["gateway"].id)
    await cb.answer()


@router.message(GatewayLanSubnets.value)
async def gateway_lan_received(message: Message, state: FSMContext, agent, store):
    from awgbot.render.textfmt import addr_codes
    slot = int((await state.get_data()).get("gw_slot") or 0)
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    if not sc.numbered(slot):                             # данных диалога нет — слота не найти
        await reask(message, store, state, f"⚠️ {addr_codes(texts.GATEWAY_GONE)}")
        return
    try:
        got = await agent.slots.lan_nets(slot, message.text or "")
    except ApiError as e:
        if not spoken(e):
            raise
        await reask(message, store, state, f"⚠️ {addr_codes(_said(e))}")   # ввод открыт, «Отмена» на месте
        return
    res = {"kept": list(got.kept), "rejected": [(r.entry, lan_why(r)) for r in got.refused],
           "twins": [(t.real, t.twin) for t in got.twins]}
    st = await state_of(agent, slot, lazy_ping=False)
    if st is None:
        await reask(message, store, state, f"⚠️ {addr_codes(texts.GATEWAY_GONE)}")
        return
    await state.clear()
    await cleanup_content(message.bot, store, message.chat.id)
    snap = ""
    rejected = res.get("rejected") or []
    from awgbot.bot.texts.routing import dialogs as td
    if len(rejected) > td.LAN_REJECTED_SHOWN:
        # отказы после ввода больше нигде не видны — все снимком; «⬅️ Назад» — на карточку слота
        from awgbot.bot.lists.snapshot import snap_param_sync
        from awgbot.bot.texts.routing.slots import slot_raw_name
        snap = await call(snap_param_sync, store, await bot_name(bridge.get("bot")), message.chat.id, "admin",
                          td.lan_rejected_title(slot_raw_name(st)), td.lan_rejected_rows(rejected),
                          GwSlotCB(action="card", slot=slot).pack())
    await send_menu(message, store,
                    with_note(texts.gateway_card_text(st, st["states"]), texts.gateway_lan_report(res, st, snap)),
                    card_kb(st, message.chat.id))


# ── имя и подпись ────────────────────────────────────────────────────────────

@router.callback_query(GwSlotCB.filter(F.action == "name"))
async def gw_slot_name(cb: CallbackQuery, callback_data: GwSlotCB, agent, store, state: FSMContext):
    """«✏️ Имя» слота — переименование устройства-шлюза с возвратом в
    «✏️ Изменить» (общий приём EditDeviceName в handlers/admin/devcards.py)."""
    st = await _state(cb, agent, callback_data.slot, lazy_ping=False)
    if st is None:
        return
    dev = st.get("device")
    if dev is None:
        await cb.answer(ui.Toast.no_slot_device, show_alert=True)
        return
    await state.set_state(EditDeviceName.value)
    await ask_here(cb, store, state, texts.device_name_prompt(dev.name), "gwedit", st["gateway"].id,
                   device_id=dev.id)
    await cb.answer()


@router.callback_query(GwSlotCB.filter(F.action == "label"))
async def gw_slot_label(cb: CallbackQuery, callback_data: GwSlotCB, agent, store, state: FSMContext):
    st = await _state(cb, agent, callback_data.slot, lazy_ping=False)
    if st is None:
        return
    await state.set_state(GatewayLabel.value)
    await ask_here(cb, store, state, texts.gateway_label_text(st), "gwedit", st["gateway"].id,
                   gw_slot=st["gateway"].id)
    await cb.answer()


def label_of(raw: str) -> str:
    """Подпись, как её запишет агент: пробелы схлопнуты, не длиннее 20 знаков. Длиннее поля
    договора ввод не уходит — прежде любую длину обрезала запись, а не отказ."""
    return " ".join(str(raw).split())[:20].strip()


@router.message(GatewayLabel.value)
async def gateway_label_received(message: Message, state: FSMContext, agent, store):
    data = await state.get_data()
    slot = int(data.get("gw_slot") or 0)
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    if await sc.slot_of(agent, slot) is None:
        # слот сняли, пока висело приглашение: ввод закрыт, выход — в меню
        await state.clear()
        await cleanup_content(message.bot, store, message.chat.id)
        await send_menu(message, store, f"⚠️ {texts.GATEWAY_GONE}", kb.to_menu())
        return
    try:
        await agent.slots.label(slot, label_of(message.text or ""))
    except ApiError as e:
        if not spoken(e):
            raise
        await reask(message, store, state, error_line(e))
        return
    after = await sc.slot_of(agent, slot)
    await state.clear()
    label = after.label if after is not None else ""
    await bridge.back_to_context(message, store, data, ROLE, note=texts.gateway_label_done(label))


__all__ = ["card_screen", "edit_screen", "gateway_label_received", "gateway_lan_received", "gw_slot_card",
           "gw_slot_edit", "gw_slot_label", "gw_slot_lan", "gw_slot_lan_ask", "gw_slot_lan_yes", "gw_slot_name",
           "gw_slot_ping", "gw_slot_pref", "gw_slot_router", "gw_slot_smb_ask", "gw_slot_smb_yes",
           "gw_slot_switch_ask", "gw_slot_switch_yes", "label_of", "list_screen", "state_of"]
