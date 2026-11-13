"""slots.py — карточки и действия слотов шлюзов."""

from __future__ import annotations

import logging
from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.common import settings
from awgbot.bot import store
from awgbot.bot import texts
from awgbot.bot import ui
from awgbot.bot import keyboards as kb
from awgbot.bot.callbacks import GwMarkCB, GwSlotCB
from awgbot.bot.errors import error_line
from awgbot.bot.states import GatewayLanSubnets, GatewayLabel
from awgbot.domain.services import ServiceError
from awgbot.bot.handlers.common import call, edit, send_menu, card_from_main, ask_here, cleanup_content, reask

log = logging.getLogger("awgbot.handlers.settings")
from ._router import router
from .gwmark import _slot_of
from .render import _render, card_kb, gateways_screen

# ── слоты шлюзов ───────────────────────────────

async def _slot_state(cb: CallbackQuery, services, slot: int, *, lazy_ping: bool = True):
    """Состояние слота для экранов — с пометкой «у шлюза нет своего бота» (gwbot)."""
    from awgbot.bot import gwbot
    try:
        st = await call(services.gateway_screen_state, slot, lazy_ping=lazy_ping)
    except ServiceError as e:
        await cb.answer(ui.toast(e), show_alert=True)
        return None
    return await gwbot.mark(services, st)


async def _render_card(cb: CallbackQuery, services, slot: int) -> bool:
    """False — слота нет, alert уже дан (второй ответ его бы перекрыл)."""
    st = await _slot_state(cb, services, slot)
    if st is None:
        return False
    await edit(cb, texts.gateway_card_text(st, st["states"]), card_kb(st, cb.message.chat.id))
    return True


async def _render_list(cb: CallbackQuery, services) -> None:
    await edit(cb, *await gateways_screen(services))


@router.callback_query(GwSlotCB.filter(F.action == "list"))
async def gw_slot_list(cb: CallbackQuery, services, state: FSMContext):
    await state.clear()
    card_from_main(cb.message.chat.id, False)      # с «Шлюзов» «Назад» карточки ведёт сюда
    await _render_list(cb, services)
    await cb.answer()


@router.callback_query(GwSlotCB.filter(F.action == "card"))
async def gw_slot_card(cb: CallbackQuery, callback_data: GwSlotCB, services, state: FSMContext):
    await state.clear()
    if await _render_card(cb, services, callback_data.slot):
        await cb.answer()


@router.callback_query(GwSlotCB.filter(F.action == "add"))
async def gw_slot_add(cb: CallbackQuery, services):
    await cb.answer()
    await _render(cb, "rt_gw", services)


@router.callback_query(GwSlotCB.filter(F.action == "failover"))
async def gw_slot_failover(cb: CallbackQuery, services):
    key = "app.routing.failover.enabled"
    try:
        await call(settings.set_value, key, not settings.get_bool(key, True))
    except settings.SettingsWriteError as e:
        await cb.answer(ui.toast(e), show_alert=True)
        return
    await _render_list(cb, services)
    await cb.answer("Автопереключение " + ("включено" if settings.get_bool(key, True) else "выключено"))


# «↔️ Связь подсетей» (peer_ask, peer_yes) — снята: связь подсетей стала частью
# VPN-транзита. Кнопки прежних сообщений падают в обработчик устаревших (stale).


@router.callback_query(GwSlotCB.filter(F.action == "smb_ask"))
async def gw_slot_smb_ask(cb: CallbackQuery, services):
    """«🗂 SMB в туннеле»: диалог на месте списка; включить без резолвера
    админа или файервола нельзя — всплывашка с причиной, не диалог."""
    on = not await call(services.smb_tunnel_on)
    if on:
        why = await call(services.smb_tunnel_unavailable)   # отказ — до диалога
        if why:
            await cb.answer(ui.toast(why), show_alert=True)
            return
    await edit(cb, texts.gateway_smb_ask(on), kb.gateway_smb_confirm(on))
    await cb.answer()


@router.callback_query(GwSlotCB.filter(F.action == "smb_yes"))
async def gw_slot_smb_yes(cb: CallbackQuery, callback_data: GwSlotCB, services):
    on = callback_data.val == "1"
    if on == await call(services.smb_tunnel_on):
        await cb.answer(texts.already_state(on))          # старый диалог: цель уже стоит
        await _render_list(cb, services)
        return
    await cb.answer()                                     # скрипт резолвера админа идёт секунды
    try:
        ok = await call(services.smb_tunnel_set, on)
    except (ServiceError, settings.SettingsWriteError) as e:
        await cb.message.answer(ui.fail("SMB в туннеле не переключён", str(e)))
        await _render_list(cb, services)
        return
    from awgbot.bot import screens
    note = (texts.SMB_TUNNEL_ON if on else texts.SMB_TUNNEL_OFF) if ok else texts.smb_tunnel_records_failed(on)
    text, markup = await gateways_screen(services)
    await edit(cb, screens.with_note(text, note), markup)


@router.callback_query(GwSlotCB.filter(F.action == "edit"))
async def gw_slot_edit(cb: CallbackQuery, callback_data: GwSlotCB, services, state: FSMContext):
    await state.clear()
    st = await _slot_state(cb, services, callback_data.slot, lazy_ping=False)
    if st is None:
        return
    await edit(cb, texts.gateway_edit_text(st), kb.gateway_edit_kb(st, two_slots=len(st["states"]) > 1))
    await cb.answer()


@router.callback_query(GwSlotCB.filter(F.action == "pref"))
async def gw_slot_pref(cb: CallbackQuery, callback_data: GwSlotCB, services):
    """Галочка на месте: у ☑️ — перенести на этот слот, у ✅ — снять вовсе."""
    gw = await call(services.db.gateway, callback_data.slot)
    if gw is None:
        await cb.answer(texts.GATEWAY_GONE, show_alert=True)
        return
    try:
        await call(services.gateway_set_preferred, None if gw.preferred else gw.id)
    except ServiceError as e:                     # слот удалили между нажатием и записью
        await cb.answer(ui.toast(e), show_alert=True)
        return
    st = await _slot_state(cb, services, gw.id, lazy_ping=False)
    if st is not None:
        await edit(cb, texts.gateway_edit_text(st), kb.gateway_edit_kb(st, two_slots=len(st["states"]) > 1))
    dev = await call(services.db.get_device, gw.device_id)
    # ⭐ снята — холодный старт оставляет трафик на последнем активном (routing_cold_start)
    await cb.answer(ui.toast("⭐ Снято: при холодном старте трафик останется на последнем активном шлюзе"
                             if gw.preferred else
                             f"⭐ {dev.name if dev else 'Этот шлюз'} — по умолчанию при холодном старте"))


@router.callback_query(GwSlotCB.filter(F.action == "ping"))
async def gw_slot_ping(cb: CallbackQuery, callback_data: GwSlotCB, services):
    """Замер сейчас; на месте — карточка слота: кнопка «📡 Пинг» есть только на
    ней (карточка устройства-шлюза со слотом и есть карточка слота,
    device_card_parts; без слота пинга нет). Экран по тексту не узнаём."""
    gw = await call(services.db.gateway, callback_data.slot)
    if gw is None:
        await cb.answer(texts.GATEWAY_GONE, show_alert=True)
        return
    ms = await call(services.gateway_ping, gw.id)
    st = await _slot_state(cb, services, gw.id, lazy_ping=False)
    if st is None:
        return
    st["ping_ms"] = ms
    await edit(cb, texts.gateway_card_text(st, st["states"]), card_kb(st, cb.message.chat.id))
    await cb.answer(texts.ping_line(ms).replace("<code>", "").replace("</code>", "") if ms is not None
                    else f"Шлюз {st['display']} не отвечает", show_alert=ms is None)


@router.callback_query(GwSlotCB.filter(F.action == "switch_ask"))
async def gw_slot_switch_ask(cb: CallbackQuery, callback_data: GwSlotCB, services):
    st = await _slot_state(cb, services, callback_data.slot, lazy_ping=False)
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
async def gw_slot_switch_yes(cb: CallbackQuery, callback_data: GwSlotCB, services):
    try:
        gw = await call(services.gateway_switch, callback_data.slot, manual=True)
    except ServiceError as e:
        await cb.answer(ui.toast(e), show_alert=True)
        return
    if callback_data.val == "l":
        await _render_list(cb, services)
    elif not await _render_card(cb, services, gw.id):
        return                                    # слота уже нет — alert дан
    st = await _slot_state(cb, services, gw.id, lazy_ping=False)
    if st is None:
        return
    await cb.answer(ui.toast(f"Трафик идёт через {st['display']}".replace("«", "").replace("»", "")))


@router.callback_query(GwSlotCB.filter(F.action == "lan_ask"))
async def gw_slot_lan_ask(cb: CallbackQuery, callback_data: GwSlotCB, services):
    """«🔀 VPN-транзит»: диалог на месте карточки.
    Без локальной подсети включать нечего — alert, не диалог."""
    st = await _slot_state(cb, services, callback_data.slot, lazy_ping=False)
    if st is None:
        return
    gw = st["gateway"]
    on = not gw.lan_mode
    if on and not gw.lan_subnets:
        await cb.answer(texts.GATEWAY_LAN_NO_SUBNET, show_alert=True)
        return
    resolver = await call(services.gateway_resolver_addr, gw) if on else ""
    await edit(cb, texts.gateway_lan_ask(st, on, resolver), kb.gateway_lan_confirm(gw.id, on))
    await cb.answer()


@router.callback_query(GwSlotCB.filter(F.action == "lan_yes"))
async def gw_slot_lan_yes(cb: CallbackQuery, callback_data: GwSlotCB, services):
    st = await _slot_state(cb, services, callback_data.slot, lazy_ping=False)
    if st is None:
        return
    on = (callback_data.val == "1") if callback_data.val in ("0", "1") else not st["gateway"].lan_mode
    if on == bool(st["gateway"].lan_mode):
        await cb.answer(texts.already_state(on))
        await _render_card(cb, services, callback_data.slot)
        return
    try:
        await call(services.gateway_set_lan_mode, callback_data.slot, on)
    except ServiceError as e:
        await cb.answer(ui.toast(e), show_alert=True)
        return
    if on:
        # диалог обещал: после включения — что настроить на роутере
        fresh = await _slot_state(cb, services, callback_data.slot, lazy_ping=False)
        if fresh is not None:
            await _show_router(cb, fresh, "mt")
    else:
        await _render_card(cb, services, callback_data.slot)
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
async def gw_slot_router(cb: CallbackQuery, callback_data: GwSlotCB, services):
    st = await _slot_state(cb, services, callback_data.slot, lazy_ping=False)
    if st is None:
        return
    await _show_router(cb, st, callback_data.val or "mt")
    await cb.answer()


@router.callback_query(GwSlotCB.filter(F.action == "lan_nets"))
async def gw_slot_lan(cb: CallbackQuery, callback_data: GwSlotCB, services, state: FSMContext):
    st = await _slot_state(cb, services, callback_data.slot, lazy_ping=False)
    if st is None:
        return
    await state.set_state(GatewayLanSubnets.value)
    await state.update_data(gw_slot=st["gateway"].id)
    # приглашение — в служебные (ask_here): после ответа оно отслужило и
    # убирается вместе с вводом; «✖️ Отмена» возвращает карточку слота на место
    await ask_here(cb, services, state, texts.gateway_lan_text(st), "gw", st["gateway"].id)
    await cb.answer()


@router.message(GatewayLanSubnets.value)
async def gateway_lan_received(message: Message, state: FSMContext, services):
    slot = int((await state.get_data()).get("gw_slot") or 0)
    await call(store.of(services).add_content_msg_id, message.chat.id, message.message_id)
    try:
        res = await call(services.gateway_set_lan_subnets, slot, message.text or "")
        st = await call(services.gateway_screen_state, slot, lazy_ping=False)
        from awgbot.bot import gwbot
        st = await gwbot.mark(services, st)
    except ServiceError as e:
        from awgbot.render.textfmt import addr_codes
        await reask(message, services, state, f"⚠️ {addr_codes(str(e))}")   # ввод открыт, «Отмена» на месте
        return
    await state.clear()
    await cleanup_content(message.bot, services, message.chat.id)
    from awgbot.bot import screens
    snap = ""
    rejected = res.get("rejected") or []
    from awgbot.bot.texts.routing import dialogs as td
    if len(rejected) > td.LAN_REJECTED_SHOWN:
        # отказы после ввода больше нигде не видны — все снимком; «⬅️ Назад» — на карточку слота
        from awgbot.bot.callbacks import GwSlotCB
        from awgbot.bot.lists.snapshot import snap_param
        from awgbot.bot.texts.routing.slots import slot_raw_name
        snap = await snap_param(services, message.chat.id, "admin", td.lan_rejected_title(slot_raw_name(st)),
                                td.lan_rejected_rows(rejected), GwSlotCB(action="card", slot=slot).pack())
    await send_menu(message, services,
                    screens.with_note(texts.gateway_card_text(st, st["states"]), texts.gateway_lan_report(res, st, snap)),
                    card_kb(st, message.chat.id))


async def gateway_edit_screen(services, slot: int):
    """(текст, клавиатура) подэкрана «✏️ Изменить» слота — для реестра экранов."""
    try:
        st = await call(services.gateway_screen_state, slot, lazy_ping=False)
    except ServiceError:
        return None
    return texts.gateway_edit_text(st), kb.gateway_edit_kb(st, two_slots=len(st["states"]) > 1)


@router.callback_query(GwSlotCB.filter(F.action == "name"))
async def gw_slot_name(cb: CallbackQuery, callback_data: GwSlotCB, services, state: FSMContext):
    """«✏️ Имя» слота — переименование устройства-шлюза с возвратом в
    «✏️ Изменить» (общий приём EditDeviceName в handlers/admin/devices.py)."""
    from awgbot.bot.states import EditDeviceName
    from awgbot.bot.handlers.common import ask_here
    st = await _slot_state(cb, services, callback_data.slot, lazy_ping=False)
    if st is None:
        return
    dev = st.get("device")
    if dev is None:
        await cb.answer(ui.Toast.no_slot_device, show_alert=True)
        return
    await state.set_state(EditDeviceName.value)
    await ask_here(cb, services, state, texts.device_name_prompt(dev.name), "gwedit", st["gateway"].id,
                   device_id=dev.id)
    await cb.answer()


@router.callback_query(GwSlotCB.filter(F.action == "label"))
async def gw_slot_label(cb: CallbackQuery, callback_data: GwSlotCB, services, state: FSMContext):
    from awgbot.bot.handlers.common import ask_here
    st = await _slot_state(cb, services, callback_data.slot, lazy_ping=False)
    if st is None:
        return
    await state.set_state(GatewayLabel.value)
    await ask_here(cb, services, state, texts.gateway_label_text(st), "gwedit", st["gateway"].id,
                   gw_slot=st["gateway"].id)
    await cb.answer()


@router.message(GatewayLabel.value)
async def gateway_label_received(message: Message, state: FSMContext, services):
    from awgbot.bot.handlers.common import back_to_context
    data = await state.get_data()
    slot = int(data.get("gw_slot") or 0)
    await call(store.of(services).add_content_msg_id, message.chat.id, message.message_id)
    gw = await call(services.db.gateway, slot)
    if gw is None:
        # слот сняли, пока висело приглашение: ввод закрыт, выход — в меню
        await state.clear()
        await cleanup_content(message.bot, services, message.chat.id)
        await send_menu(message, services, f"⚠️ {texts.GATEWAY_GONE}", kb.to_menu())
        return
    try:
        await call(services.gateway_set_label, slot, message.text or "")
        gw = await call(services.db.gateway, slot)
    except ServiceError as e:
        await reask(message, services, state, error_line(e))
        return
    await state.clear()
    await back_to_context(message, services, data, "admin",
                          note=texts.gateway_label_done(gw.label if gw is not None else ""))


async def _remove_ask(cb: CallbackQuery, services, slot: int) -> None:
    st = await _slot_state(cb, services, slot, lazy_ping=False)
    if st is None:
        return
    dev = st.get("device")
    if dev is None:
        await cb.answer(ui.Toast.no_slot_device, show_alert=True)
        return
    other = next((x for x in st["states"] if x["gateway"].id != slot), None)
    await cb.answer()
    await edit(cb, texts.gateway_remove_ask(dev, state=st, other=other),
               kb.gateway_remove_confirm(slot))


@router.callback_query(GwSlotCB.filter(F.action == "remove_ask"))
async def gw_slot_remove_ask(cb: CallbackQuery, callback_data: GwSlotCB, services):
    await _remove_ask(cb, services, callback_data.slot)


@router.callback_query(GwMarkCB.filter(F.action == "remove_ask"))
async def gateway_remove_ask(cb: CallbackQuery, callback_data: GwMarkCB, services):
    """«🛑 Не шлюз?» из карточки устройства и старые сообщения без слота."""
    slot = _slot_of(callback_data)
    if not slot and callback_data.device_id:
        gw = await call(services.db.gateway_by_device, callback_data.device_id)
        slot = gw.id if gw else 0
    if not slot:
        first = await call(services.gateway_first_slot)
        if first is None:
            await cb.answer("Шлюз не назначен", show_alert=True)
            return
        slot = first.id
    await _remove_ask(cb, services, slot)


@router.callback_query(GwSlotCB.filter(F.action == "remove_yes"))
async def gw_slot_remove_yes(cb: CallbackQuery, callback_data: GwSlotCB, services):
    from awgbot.bot import screens
    from awgbot.infra.routing import RoutingError
    await cb.answer("Снимаю…")
    try:
        prev = await call(services.gateway_remove, callback_data.slot or None)
    except (ServiceError, RoutingError) as e:
        # перекладка трафика на другой слот (gateway_switch) отказала — слот на
        # месте: причина и экран слотов, а не упавший обработчик без ответа
        text, markup = await gateways_screen(services)
        await edit(cb, screens.with_note(text, error_line(e)), markup)
        return
    if prev is None:
        await edit(cb, "Шлюз и так не назначен", kb.settings_back("rt"))
        return
    states = await call(services.gateway_states)
    now_active = next((x for x in states if x.get("active")), None)
    card_from_main(cb.message.chat.id, False)
    text, markup = await gateways_screen(services)
    note = texts.gateway_removed(prev, now_active)
    if await call(services.gw_bot_token, callback_data.slot or None):
        # запись env не удалась — журнал молчать не должен: что и где убрать руками
        var, path = await call(services.gw_token_env_info, callback_data.slot or None)
        note += "\n" + texts.gw_token_not_forgotten(prev.name, var, path)
    await edit(cb, screens.with_note(text, note), markup)


@router.callback_query(GwMarkCB.filter(F.action == "remove_yes"))
async def gateway_remove_yes(cb: CallbackQuery, callback_data: GwMarkCB, services):
    await gw_slot_remove_yes(cb, GwSlotCB(action="remove_yes", slot=_slot_of(callback_data)), services)
