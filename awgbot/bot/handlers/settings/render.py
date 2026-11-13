"""render.py — экраны ролевых разделов основного бота (_screen — его
br.role_screens; общие разделы рисует bot/sections) и уведомление «шлюз
настроен»."""

from __future__ import annotations

import logging
from aiogram.types import CallbackQuery, InlineKeyboardMarkup
from awgbot.common import config
from awgbot.common import settings
from awgbot.bot import store
from awgbot.bot import texts
from awgbot.bot.roles import MAIN
from awgbot.bot import keyboards as kb
from awgbot.bot.handlers.common import call, edit, send_menu, card_is_from_main, card_is_from_devices, edit_nav

log = logging.getLogger("awgbot.handlers.settings")

# ── рендер экранов ───────────────────────────────────────────────────────────
async def _screen(sec: str, services, key: str = "", *, bot=None, chat_id: int = 0):
    """(text, markup) ролевого раздела sec; общие разделы обеих ролей — в
    bot/sections/ (sections.screen), сюда они не приходят. `bot` и `chat_id` —
    бот и чат нажатия (раздел «🛡 SSH-доступ» берёт из них имя бота для ссылки
    и страницу списка); не названы — из данных текущего события.

    Корутина, а не обычная функция: разделы «rt» ходят в БД и в
    self_check (тот при холодном кэше запускает ip/ipset/iptables). Синхронный
    вызов держал бы event loop на время рисования экрана — а рядом крутятся
    тик живости и polling. Все остальные разделы чисто текстовые, им await
    ничего не стоит.
    """
    from awgbot.bot import sections
    if sections.available(MAIN, sec):
        return await sections.screen(sec, MAIN, services, key)
    if sec == "subs":
        return texts.settings_subs_text(), kb.settings_subs()
    if sec == "rsv_dns":
        from awgbot.bot.screens import bridge
        if bridge.get("agent") is not None:            # над агентом; вне события — прежняя сборка
            from awgbot.bot.screens import reserve as rs
            return rs.dns_parts(await bridge.get("agent").reserve.dns())
        from .reserve.card import dns_screen
        return await dns_screen(services)
    if sec == "rsv_c9":
        from awgbot.bot.screens import bridge
        if bridge.get("agent") is not None:            # над агентом; вне события — прежняя сборка
            from .reserve.c9wait import c9_screen
            return await c9_screen(bridge.get("agent"))
        from .reserve import movebridge
        return await movebridge.c9_screen(services)
    if sec == "rsv":
        from awgbot.bot import roles
        from awgbot.bot.screens import bridge
        if roles.is_guest(services):                   # по привету агента; вне события — прежний слой
            if bridge.get("agent") is not None:        # над агентом; вне события — прежняя сборка
                from .reserve.guest import guest_screen
                return await guest_screen(bridge.get("agent"))
            from .reserve import movebridge
            return await movebridge.guest_screen(services)
        if bridge.get("agent") is not None:            # над агентом; вне события — прежняя сборка
            from awgbot.bot.screens import reserve as rs
            return await rs.screen(bridge.get("agent"), bridge.get("bot"))
        from .reserve.card import reserve_screen
        return await reserve_screen(services)
    if sec == "srv":
        d = await call(services.server_screen)
        offer = (d.get("private_dns") or {}).get("mode") == "public"
        return (texts.settings_server_text(d),
                kb.settings_server(d.get("migration_blocked", ""), private_dns_offer=offer))
    if sec == "dns":
        info = await call(services.private_dns_info)
        blocked = await call(services.migration_blocked_reason)
        return texts.private_dns_offer(info["target"], blocked), kb.private_dns_choices(bool(blocked))
    if sec == "mig_prep":
        d = await call(services.migration_prepare_data)
        if d["blocked"]:
            return (texts.settings_server_text(await call(services.server_screen)),
                    kb.settings_server(d["blocked"]))
        return texts.migration_prepare_intro(d), kb.migration_prepare_confirm()
    if sec == "fw":
        # над агентом события: раздел одной пачкой, страница списка — чата смотрящего; вне события —
        # прежний слой
        from awgbot.bot.screens import bridge, firewall as fws
        agent = fws.agent_of_event()
        if agent is not None:
            chat = chat_id or int(getattr(bridge.get("event_chat"), "id", 0) or 0)
            return fws.parts(await fws.view(agent, await fws.bot_name(bot or bridge.get("bot"))), chat)
        st = await call(services.firewall_screen)
        from awgbot.bot import paging
        return texts.settings_firewall_text(st), kb.settings_firewall(
            st, page=paging.page_of(config.ADMIN_ID, "fw"))
    if sec == "rt":
        return await gateways_screen(services)
    if sec == "rt_gw":
        # выключатель читает агент от нажавшего (вне события — модуль агента в процессе); кандидаты в
        # шлюзы и строки слотов договор слотов боту ещё не отдаёт — прежним слоем
        from awgbot.bot.sections import conf
        held = await conf.read(services, ["app.routing.enabled"])
        if not config.ROUTING_ENABLED or not held.get_bool("app.routing.enabled", False):
            return texts.SETTINGS_ROUTING_SUBOFF, kb.settings_back("rt")
        cands = await call(services.gateway_candidates)
        slot = int(key or 0)
        states = await call(services.gateway_states)
        if slot:
            st = next((x for x in states if x["gateway"].id == slot), None)
            if st is None:
                return f"⚠️ {texts.GATEWAY_GONE}", kb.settings_back("rt")
            return texts.gateway_replace_intro(st), kb.gateway_choose_kind(bool(cands), slot)
        if states:
            if len(states) >= config.ROUTING_GATEWAYS_MAX:
                return f"⛔ {texts.gateways_full(len(states), config.ROUTING_GATEWAYS_MAX)}", kb.settings_back("rt")
            return texts.GATEWAY_STANDBY_CHOOSE_INTRO, kb.gateway_choose_kind(bool(cands), 0)
        return texts.GATEWAY_CHOOSE_INTRO, kb.gateway_choose_kind(bool(cands), 0)
    if sec in ("rt_lists", "rt_users", "rt_mon", "rt_params"):
        # Подразделы существуют только при включённой функции. Колбэк приходит
        # и из старого сообщения — тогда честно говорим, что раздел пуст.
        # Выключатель и подраздел читает агент от нажавшего; вне события — прежний слой.
        from awgbot.bot.sections import conf
        held = await conf.read(services, ["app.routing.enabled"])
        if not config.ROUTING_ENABLED or not held.get_bool("app.routing.enabled", False):
            return texts.SETTINGS_ROUTING_SUBOFF, kb.settings_back("rt")
        if sec in ("rt_mon", "rt_lists", "rt_params"):
            agent = conf.client_of(services)
            if agent is not None:
                from awgbot.bot.screens import rfaccess as rf
                return await rf.params_parts(agent)
            info = await call(services.routing_monitor_info)
            lists = await call(services.routing_lists_info)
            return texts.routing_params_text(info, lists), kb.routing_params_kb(info, lists["every_hours"])
        from .sections import _users_screen
        return await _users_screen(services)
    return await sections.screen("root", MAIN, services)


async def gateways_screen(services, chat_id: int = 0):
    """Экран «🛰 Шлюзы» с главной: не развёрнуто / спит до перезапуска /
    выключено / слоты со строками состояния. В событии — чтениями агента
    (bot/screens/gateways); вне события — прежней сборкой ниже."""
    from awgbot.bot.sections import conf
    viewer = chat_id or config.ADMIN_ID                   # чей номер страницы слотов: смотрящего, иначе основной
    agent = conf.client_of(services)
    if agent is not None:
        from awgbot.bot.screens import gateways as gws
        return await gws.screen(agent, chat_id=viewer, bot_username=getattr(services, "bot_username", "") or "")
    if not config.ROUTING_ENABLED and not await call(services.routing_provisioned):
        return texts.ROUTING_PROVISION_INTRO, kb.gateways_kb((), provisioned=False)
    if not config.ROUTING_ENABLED:
        # обвязка есть, интерфейс линка читается при старте — до перезапуска
        # функция спит; колбэк приходит и из старого сообщения
        return texts.SETTINGS_ROUTING_ABSENT, kb.gateways_kb((), awake=False)
    if not settings.get_bool("app.routing.enabled", False):
        return texts.GATEWAYS_OFF, kb.gateways_kb((), enabled=False)
    states = await call(services.gateway_states)
    status = await call(services.routing_status)
    switched = await call(services.db.get_state, services._RT_SWITCHED_KEY)
    auto = settings.get_bool("app.routing.failover.enabled", True)
    peer = await call(services.gateway_peer_nets_info) if len(states) > 1 else None
    lists = await call(services.routing_lists_info) if states else None
    joins = await call(services.gwjoin_new_cards) if hasattr(services, "gwjoin_new_cards") else []
    text = texts.gateways_text(states, status=status, switched_at=switched or "", auto_on=auto,
                               peer_info=peer, lists=lists, joins=joins)
    # тумблер — только при слотах (снятие последнего его выключает)
    smb = (await call(services.smb_tunnel_on)) if states else None
    # живая команда подключения занимает номер слота — и в «➕ Резерв» тоже
    from awgbot.bot import paging
    return text, kb.gateways_kb(states, can_add=len(states) + len(joins) < config.ROUTING_GATEWAYS_MAX,
                                failover_on=auto, smb_on=smb, joins=joins,
                                page=paging.page_of(viewer, "rt_gw"))


async def _render(cb: CallbackQuery, sec: str, services, key: str = ""):
    text, markup = await _screen(sec, services, key, bot=cb.bot, chat_id=cb.message.chat.id)
    await edit(cb, text, markup)


async def _render_nav(cb: CallbackQuery, sec: str, services, key: str = ""):
    """Раздел после диалога settingscore — через edit_nav: запасной путь edit()
    (сообщение удалено или слишком старое) шлёт новое, и оно обязано стать
    живым меню, иначе в чате два меню."""
    text, markup = await _screen(sec, services, key, bot=cb.bot, chat_id=cb.message.chat.id)
    await edit_nav(cb, services, text, markup)


async def _shared(cb: CallbackQuery, callback_data, services, state=None) -> bool:
    """Колбэк общего раздела — диспетчеру bot/sections (сюда он приходит
    только из тестов, которые зовут прежние обработчики напрямую); True —
    обработан."""
    from awgbot.bot import sections as secs
    packed = secs.resolve(MAIN, callback_data.pack())
    if packed is None:
        return False
    await secs.handle(cb, packed, services, state, MAIN)
    return True


async def _record(cb: CallbackQuery, text: str, services):
    """Оставить в чате СЛЕД события и вернуть раздел следующим сообщением.

    Начало, отмена и завершение переезда — из тех событий, о которых потом
    спрашивают «когда это было и чем кончилось». Ветка настроек живёт до
    следующей навигации и унесла бы ответ с собой: экран переписывается, и от
    итога не остаётся ничего.

    На записи одна «Скрыть» (на сутки): это не навигация и второго живого
    меню не создаёт — указатель меню уже у нового (send_menu с keep_id его не
    гасит). Раздел приходит следом новым сообщением, как отчёт о рассылке.
    """
    from awgbot.bot import keyboards as _kb
    await edit(cb, text, _kb.hide_only())
    from awgbot.bot import sections
    await send_menu(cb.message, services, *await sections.screen("svc", MAIN, services),
                    keep_id=cb.message.message_id)


async def _bundle_display(services, slot_id: int) -> tuple[str, dict]:
    """(«имя» слота для подписи, бот шлюза); слота уже нет — «шлюз N»."""
    gw = await call(services.db.gateway, slot_id)
    if gw is None:
        return f"шлюз {slot_id}", {}
    return await call(services._gw_display, gw), (await call(services.gw_bot_identity, gw.id) or {})


async def bundle_installed(bot, services, slot_id: int) -> None:
    """Агент нового шлюза впервые вышел на связь каналом: админу «✅ Шлюз …
    успешно настроен» со ссылкой на бота шлюза — без кнопок, как контент;
    живое меню выше остаётся живым, второго не нужно."""
    display, agent_bot = await _bundle_display(services, slot_id)
    sent = await bot.send_message(config.ADMIN_ID, texts.gateway_installed_text(display, agent_bot))
    await call(store.of(services).add_content_msg_id, config.ADMIN_ID, sent.message_id)


def card_kb(st: dict, chat_id: int | None) -> InlineKeyboardMarkup:
    """Клавиатура карточки слота: выход на главную, если карточку открыли
    ссылкой оттуда (common.card_from_main), в «📱 Мои устройства», если пришли из них
    (card_from_devices), иначе в список или раздел."""
    return kb.gateway_card(st, back_to_list=len(st["states"]) > 1,
                           back_main=card_is_from_main(chat_id), back_devices=card_is_from_devices(chat_id))
