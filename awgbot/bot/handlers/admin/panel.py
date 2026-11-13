"""
handlers/admin/panel.py — панель администратора.

/start админа (в том числе ссылки на экраны панели), главная, список без
профиля; общие помощники панели (_panel_parts / _return_panel /
restore_panel_after_restart), которыми пользуются остальные роутеры пакета.

Главная и экраны за её счётчиками (онлайн, истекающие, трафик) в событии чата
собираются над клиентом агента (bot/screens/panel, bot/screens/counters;
обработчики счётчиков — handlers/admin/counters); вне события (обработчик позван
напрямую, восстановление после перезапуска) — прежней сборкой ниже. РФ-доступ
главной — чтение модуля маршрутизации (`routing.admin_shown`), строка резерва —
чтение модуля резерва (`reserve.main_status`) словами бота; что агент ещё не даёт —
строку гостевого экземпляра и строку резерва у него же, — добирается прежним слоем
одним заходом (_legacy).
"""

from __future__ import annotations

from awgbot.common import config
from awgbot.bot import keyboards as kb
from awgbot.bot import links, texts
from aiogram import F, Router
from aiogram.filters import CommandObject, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.handlers.common import (call, edit_nav, purge_menus, cleanup_content, send_menu, card_from_main,
                                        show_screen)
from awgbot.bot.notifier import send_notifications
from awgbot.bot.handlers.common import send_menu_to
from awgbot.bot.screens import bridge
from awgbot.bot.screens import counters as ct
from awgbot.bot.screens import panel as pn

router = Router(name="admin.panel")


def _bot(services) -> str:
    return getattr(services, "bot_username", "") or ""


def _menu_markup_from(snap: dict):
    ac = snap["ac"]
    return kb.admin_main(routing_visible=snap["rt_visible"],
                         self_client_id=(ac.id if ac else 0), guest=bool(config.GUEST))


def _panel_text_from(services, snap: dict) -> str:
    text = texts.admin_panel(snap["st"], snap["routing_ok"], migration=snap["mig"], rf=snap.get("rf"),
                             bot_username=_bot(services), expiring=snap["expiring"],
                             routing_info=snap.get("routing_info"), unassigned=snap.get("unassigned", 0),
                             update_tag=snap.get("update_tag", ""), update_run=snap.get("update_run"),
                             rsv_line=snap.get("rsv_line", ""), rsv=snap.get("rsv") or None)
    if config.GUEST:
        # гость: первая строка — где работаю и почему (Т-РГ1)
        from awgbot.bot.texts.reserve import guest as gt
        text = gt.main_line(snap.get("guest") or services.guest_state()) + "\n\n" + text
    return text


def _legacy(services, guest: bool) -> pn.Legacy:
    """Что главной пока даёт прежний слой (bot/screens/panel): у гостевого экземпляра — его
    состояние и строка резерва; одним заходом в поток. РФ-доступ и строка резерва сервера — у
    агента (`_panel_parts`)."""
    if not guest:
        return pn.Legacy()
    return pn.Legacy(rsv_line=services.reserve_main_line() if hasattr(services, "reserve_main_line") else "",
                     rsv=services.reserve_main_status() if hasattr(services, "reserve_main_status") else {},
                     guest=services.guest_state())


async def _panel_parts(services):
    """(текст, клавиатура) главной: в событии чата — пачкой агента, РФ-доступом модуля маршрутизации
    и одним заходом в прежний слой; вне события — из ОДНОГО снимка прежнего слоя в одном потоке."""
    agent = bridge.get("agent")
    if agent is not None:
        import dataclasses
        from awgbot.bot.screens import rfaccess as rf
        guest = "guest" in agent.caps
        head = await pn.read(agent)
        rt = await agent.routing.admin_shown()
        legacy = dataclasses.replace(await call(_legacy, services, guest), rt_visible=rt.visible, routing_ok=rt.ok,
                                     routing_info=rf.admin_info(rt.line))
        if not guest:
            from awgbot.bot.texts.reserve import mainline
            st = await agent.reserve.main_status()
            legacy = dataclasses.replace(legacy, rsv=mainline.main_status(st), rsv_line=mainline.main_line(st))
        return pn.parts(head, legacy, bot_username=_bot(services), guest=guest)
    snap = await call(services.admin_panel_snapshot)
    return _panel_text_from(services, snap), _menu_markup_from(snap)


async def _return_panel(message, services, keep_id=None) -> None:
    """Показать главную новым сообщением — единый «выход» из любого диалога.
    Гасит прежнее активное меню и стирает служебные сообщения диалога."""
    await cleanup_content(message.bot, services, message.chat.id)
    await send_menu(message, services, *await _panel_parts(services), keep_id=keep_id)


async def restore_panel_after_restart(bot, services) -> None:
    """Исполнить обещание «вернётся через несколько секунд»: отчёт на месте
    обещания (остаётся в чате), главная — следующим сообщением."""
    waiting = await call(services.pop_restart_wait)
    if waiting is None:
        return
    chat_id, mid = waiting
    try:
        await bot.edit_message_text(texts.BOT_RESTARTED, chat_id=chat_id,
                                    message_id=mid, reply_markup=None)
    except Exception:                                  # noqa: BLE001
        pass          # сообщение удалили — отчёт потерян, панель важнее
    await send_menu_to(bot, services, chat_id, *await _panel_parts(services))


# ── экраны шапки ─────────────────────────────────────────────────────────────

def _page(chat_id: int, screen: str, ref: int = 0) -> int:
    """Страница экрана-списка, на которой человек был (память paging, до рестарта)."""
    from awgbot.bot import paging
    return paging.page_of(chat_id or config.ADMIN_ID, screen, ref)


def _viewer():
    """Клиент агента и «кто я» события чата; вне события — (None, None): экран прежней сборкой."""
    return bridge.get("agent"), bridge.get("who")


async def expiring_screen(services, chat_id: int = 0):
    agent, who = _viewer()
    if agent is not None:
        return await ct.expiring_screen(agent, who, chat_id, _bot(services))
    rows = await call(services.expiring_subscriptions)
    pg = texts.expiring_page(rows, _bot(services), page=_page(chat_id, "expiring"))
    return pg.text, kb.expiring_kb(rows, pg)


async def online_screen(services, chat_id: int = 0):
    """Живой экран: последней строкой — «обновлено в … 🔄» ссылкой на самого
    себя (/start online перерисовывает экран на месте, с той же страницы)."""
    agent, who = _viewer()
    if agent is not None:
        return await ct.online_screen(agent, who, chat_id, _bot(services))
    from awgbot.util import timeutil
    devs = await call(services.online_devices)
    refreshed = texts.refreshed_line(_bot(services), texts.ONLINE_PAYLOAD, timeutil.now())
    pg = texts.online_devices_page(devs, _bot(services), refreshed=refreshed, page=_page(chat_id, "online"))
    return pg.text, kb.online_devices_kb(pg)


async def unassigned_screen(services, chat_id: int = 0):
    service_id = await call(services.db.get_service_client_id)
    devices = await call(services.db.list_devices, service_id)
    from awgbot.bot import paging
    return (texts.unassigned_text(len(devices)),
            kb.unassigned_devices(devices, page=paging.page_of(chat_id or config.ADMIN_ID, "unassigned")))


async def traffic_profiles_screen(services, chat_id: int = 0):
    agent, who = _viewer()
    if agent is not None:
        return await ct.traffic_profiles_screen(agent, who, chat_id, _bot(services))
    rows = await call(services.traffic_by_profile)
    tot = await call(services.db.get_total_month_traffic)
    rf = await call(services.rf_screen_data)
    rf_total = (rf["rx"], rf["tx"]) if await call(services.rf_line_visible) else None
    pg = texts.traffic_profiles_page(rows, _bot(services), (int(tot["rx"]), int(tot["tx"])),
                                     rf_total=rf_total, outside=rf.get("outside", 0), page=_page(chat_id, "traffic"))
    return pg.text, kb.traffic_profiles_kb(pg)


async def traffic_devices_screen(services, client_id: int, chat_id: int = 0):
    agent, who = _viewer()
    if agent is not None:
        return await ct.traffic_devices_screen(agent, who, client_id, chat_id, _bot(services))
    client = await call(services.db.get_client, client_id)
    if client is None:
        return None
    rows = await call(services.traffic_by_device, client_id)
    t = await call(services.db.get_client_traffic, client_id)
    rf = await call(services.db.get_client_rf, client_id)
    rf_total = rf if await call(services.rf_client_visible, client, rf) else None
    pg = texts.traffic_devices_page(client, rows, (int(t["rx_month"]), int(t["tx_month"])), rf_total=rf_total,
                                    bot_username=_bot(services), page=_page(chat_id, "traffic_dev", client_id))
    return pg.text, kb.traffic_devices_kb(pg, client_id)


async def migration_overview_screen(services, chat_id: int = 0):
    from awgbot.bot import ui
    from awgbot.bot.keyboards.common import page_row
    d = await call(services.migration_overview)
    pg = texts.migration_overview_page(d, _bot(services), page=_page(chat_id, "migration"))
    nav = page_row("migration", 0, pg, Menu(action="migration"))
    return pg.text, ui.rows(nav or None, ui.to_menu(Menu(action="main")))


async def migration_client_screen(services, client_id: int, chat_id: int = 0):
    from awgbot.bot import ui
    from awgbot.bot.keyboards.common import page_row
    client = await call(services.db.get_client, client_id)
    if client is None:
        return None
    rows = await call(services.migration_client_devices, client_id)
    pg = texts.migration_client_page(client, rows, _bot(services), page=_page(chat_id, "migration_cl", client_id))
    nav = page_row("migration_cl", client_id, pg, ClientCB(action="mig", client_id=client_id))
    return pg.text, ui.rows(nav or None, ui.back(Menu(action="migration")))


async def gateway_card_screen(services, slot: int, chat_id: int | None = None):
    """Карточка слота по ссылке с главной: «Назад» с неё — на главную."""
    from awgbot.domain.services import ServiceError
    from awgbot.bot.handlers.settings import card_kb
    try:
        st = await call(services.gateway_screen_state, slot)
    except ServiceError:
        return "🛰 Выбранный шлюз снят", kb.settings_back("rt")
    from awgbot.bot import gwbot
    st = await gwbot.mark(services, st)                   # куда отправлять человека: чат бота шлюза или команда
    # пометку «с главной» ставит переход по ссылке (ниже), а не сам экран: его
    # рисует и «✖️ Отмена» диалогов карточки, и пометка залипала бы навсегда
    return texts.gateway_card_text(st, st["states"]), card_kb(st, chat_id)


# грамматика ссылок — bot/links.py (её знает и уведомитель: метка «-n»); имя
# здесь — для пакета handlers.admin и тестов, обработчик зовёт links напрямую
parse_link = links.parse_admin


async def _traffic_deep_link(message: Message, services, payload: str,
                             state: FSMContext | None = None) -> bool:
    """Переход по ссылке из шапки, экрана или уведомления: экран — на месте
    живого меню (из уведомления, «-n» — новым сообщением внизу), команда
    убирается из чата. «list-…» — экран со всем списком."""
    if payload == texts.REFRESH_PAYLOAD:
        # «обновлено в … 🔄» на главной: разово дёрнуть сервер и /proc,
        # главную перерисовать на месте (команду из чата убирает show_screen)
        notes = await call(services.refresh_status_now)
        if not await show_screen(message, services, "admin", None, "main"):
            await _return_panel(message, services)
        await send_notifications(message.bot, notes)
        return True
    from awgbot.bot import lists
    from awgbot.util import listlink
    lst = listlink.parse(payload)
    if lst is not None:
        # вида у роли нет — как незнакомая ссылка: /start с уборкой меню
        return await lists.open_link(message, services, "admin", None, lst)
    payload, new = links.strip_new(payload)
    link = links.parse_admin(payload)
    if link is None:
        return False
    kind, ref = link
    if kind == "extend" and state is not None:
        await state.update_data(return_to="expiring")
    if kind == "gw":
        card_from_main(message.chat.id, True)         # «Назад» с карточки — на главную
    if not await show_screen(message, services, "admin", None, kind, ref, new=new):
        await _return_panel(message, services)
    return True


# ─────────────────────────────────────────────────────────────────────────────
# /start и главная
# ─────────────────────────────────────────────────────────────────────────────

@router.message(CommandStart())
async def admin_start(message: Message, services, state: FSMContext,
                      command: CommandObject | None = None):
    await state.clear()
    card_from_main(message.chat.id, False)         # /start — заново: пометка «карточка с главной» снята
    payload = ((command.args if command is not None else "") or "").strip()
    if payload and await _traffic_deep_link(message, services, payload, state):
        return
    # /start — «начать заново»: все прошлые меню из чата долой, не только кнопки
    await purge_menus(message.bot, services, message.chat.id)
    await _return_panel(message, services)


@router.callback_query(Menu.filter(F.action == "migration"))
async def admin_migration_overview(cb: CallbackQuery, services):
    await edit_nav(cb, services, *await migration_overview_screen(services, cb.message.chat.id))
    await cb.answer()


@router.callback_query(ClientCB.filter(F.action == "mig"))
async def admin_migration_client(cb: CallbackQuery, callback_data: ClientCB, services):
    """Переезд профиля — колбэком (листание страниц отдаёт его заново)."""
    parts = await migration_client_screen(services, callback_data.client_id, cb.message.chat.id)
    if parts is None:
        from awgbot.bot import ui
        await cb.answer(ui.Toast.no_profile, show_alert=True)   # профиль сняли, пока экран висел
        return
    await edit_nav(cb, services, *parts)
    await cb.answer()


@router.message(F.document, StateFilter(None))
async def admin_document(message: Message, services, state: FSMContext):
    """Файл в чате без активного диалога: резервная копия → предложить
    восстановление. Прочие файлы молча не трогаем."""
    from awgbot.bot.handlers import restore as rs
    if rs.looks_like_backup(message.document):
        await rs.offer_restore(message, services, state)


# экраны за счётчиками главной — обработчики над клиентом агента; импорт здесь, на их прежнем
# месте среди обработчиков панели: порядок проверки фильтров роутера прежний
from awgbot.bot.handlers.admin import counters as _counters  # noqa: E402
admin_expiring, admin_online = _counters.admin_expiring, _counters.admin_online
admin_traffic_devices, admin_traffic_profiles = _counters.admin_traffic_devices, _counters.admin_traffic_profiles


@router.callback_query(Menu.filter(F.action == "unassigned"))
async def unassigned_list(cb: CallbackQuery, services):
    await edit_nav(cb, services, *await unassigned_screen(services, cb.message.chat.id))
    await cb.answer()


@router.callback_query(Menu.filter(F.action == "main"))
async def admin_main_menu(cb: CallbackQuery, services, state: FSMContext):
    await cb.answer()                                  # спиннер гаснет сразу
    await state.clear()
    card_from_main(cb.message.chat.id, False)          # с главной карточка открывается заново
    await cleanup_content(cb.bot, services, cb.message.chat.id, keep=cb.message.message_id)
    await edit_nav(cb, services, *await _panel_parts(services))


@router.callback_query(Menu.filter(F.action == "refresh"))
async def refresh_status(cb: CallbackQuery, services):
    """Кнопка «🔄 Обновить» прежних сообщений: разово дёргает сервер и /proc,
    пишет в state, перерисовывает главную (теперь — ссылка в тексте)."""
    await cb.answer("Обновляю…")
    notes = await call(services.refresh_status_now)
    await edit_nav(cb, services, *await _panel_parts(services))
    await send_notifications(cb.bot, notes)
