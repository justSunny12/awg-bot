"""
screens — реестр экранов: (вид, ref) → (текст, клавиатура).

Одна точка для входов, которым нужен экран без нажатия на его кнопку:
возврат после текстового ввода и «✖️ Отмена» (handlers/common.py: ask_here,
back_to_context), ссылки /start <payload> в текстах, кнопки в уведомлениях,
«🔄 Повторить» под заглушкой «агент не отвечает» (screens/retry.py).
Сборщики экранов живут в роутерах ролей; реестр их только зовёт, поэтому
импорты ленивые — модуль не тянет хендлеры при загрузке.

Виды (kind):
  main     главная роли (admin / client / invited)
  set_<раздел>  раздел настроек, куда «✖️ Отмена» под приглашением к вводу
           возвращает (ref — параметр раздела, например слот); общие разделы
           обеих ролей — bot/sections, ролевые — через br.role_screens
           (агент: set_ssh, set_lan)
  devices  «📱 Устройства» пользователя и гостя
  dev      карточка устройства (ref — id устройства; пользователь: своё или
           удерживаемое, гость: удерживаемое)
  sub      «💳 Подписка» пользователя
  rf       «🇷🇺 РФ-доступ» (ref — id профиля; у пользователя и гостя — свой)
  sites    «📋 Сайты» РФ-доступа (ref — id профиля)
  guide    шаг 0 гайда подключения (ref — вариант: 0 connect, 1 connect_apple)
  админ:   cl (карточка профиля), edit («✏️ Изменить»), clients, extend
           (экран продления), dev, gwdev (карточка устройства-шлюза по нажатию в
           чате: карточка слота), devices («📱 Мои устройства»), online,
           expiring, unassigned, traffic, traffic_dev (ref — профиль), gw
           (карточка слота), gwedit («✏️ Изменить» слота), migration,
           migration_cl (обзор переезда и профиль в нём), upd (раздел обновлений)
  агент шлюза (config.ROLE == "gateway"; человек в чате — админ): только
           main (панель) и set_<раздел>

note — итог только что сделанного: первой строкой экрана, до следующего
перехода («✅ Имя устройства: A → B»).
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def with_note(text: str, note: str) -> str:
    """Итог первой строкой экрана. Запоминается в контексте задачи (lists/msgs.NOTE):
    посредник сессии положит его в запись сообщения — по нему погашенное меню
    становится следом."""
    if not note:
        return text
    from awgbot.bot.lists import msgs
    msgs.NOTE.set(note)
    return f"{note}\n\n{text}"


async def render(kind: str, ref: int = 0, *, services, role: str, client=None,
                 chat_id: int = 0, note: str = "", state=None):
    """(text, markup) экрана или None, если экрана нет (чужой ref, роль без
    такого экрана). Ошибок наружу не бросает — вызывающий подставит главную.
    Кроме одной: агент не ответил (AgentDown) — главная его тоже не дождётся, и
    человек остался бы без ответа; отказ уходит наверх (заглушка, bot/errors.py)
    и помнит этот экран — его повторит «🔄 Повторить»."""
    from awgbot.bot.agent.client import AgentDown
    try:
        parts = await _render(kind, int(ref or 0), services, role, client, chat_id, state)
    except AgentDown as e:
        if e.screen is None:
            e.screen = (kind, int(ref or 0))
        raise
    except Exception as e:                             # noqa: BLE001
        log.warning("screens: экран %s/%s не собрался: %s", kind, ref, e)
        return None
    if parts is None:
        return None
    text, markup = parts
    return with_note(text, note), markup


async def _render(kind: str, ref: int, services, role: str, client, chat_id: int, state=None):
    from awgbot.bot import roles, sections
    if roles.current() is roles.GATEWAY:
        # агент: человек в чате — админ, экраны — панель и разделы настроек
        from awgbot.bot.handlers import gateway as gwh
        if kind == "main":
            return await gwh._panel_parts(services)
        if kind.startswith("set_"):
            return await sections.screen(kind[4:], roles.GATEWAY, services, str(ref or ""))
        return None
    if role == "peer_admin":
        from awgbot.bot.handlers import peeradmin
        from awgbot.bot.screens import bridge, reserve as rs
        if kind != "main":
            return None
        if bridge.get("agent") is not None:            # экран роли над агентом; вне события — прежняя сборка
            return await rs.peer_admin_parts(bridge.get("agent"), in_card=False)
        return await peeradmin._screen(services)
    if role == "admin":
        from awgbot.bot.handlers.admin import panel, clients, devices
        if kind == "main":
            return await panel._panel_parts(services)
        if kind in ("rf", "sites"):
            return await _rf_screen(services, None, ref, kind, chat_id, state)
        from awgbot.bot.screens import bridge, profiles as pf
        agent = bridge.get("agent")
        if kind == "cl":
            # карточка над агентом; вне события — прежняя сборка; нет её (или профиль администратора) — главная
            if agent is not None:
                from awgbot.bot.handlers.admin.clients import cards
                parts = await cards.card_parts(agent, ref, await pf.bot_name(bridge.get("bot")))
            else:
                parts = await clients.client_card_parts(services, ref)
            return parts if parts is not None else await panel._panel_parts(services)
        if kind == "edit":
            # экран над агентом; вне события (обработчик позван напрямую) — прежняя сборка
            if agent is not None:
                return await pf.edit_screen(agent, ref)
            return await clients.client_edit_parts(services, ref)
        if kind == "clients":
            if agent is not None:
                from awgbot.bot.screens import profcard
                return await profcard.list_screen(agent, chat_id)
            return await clients.clients_screen(services, chat_id)
        if kind == "extend":
            # сюда — только по ссылке из «Истекают» и уведомления: «Отмена» туда же
            from awgbot.bot.callbacks import Menu
            if agent is not None:
                return await pf.extend_screen(agent, ref, await pf.bot_name(bridge.get("bot")),
                                              cancel_to=Menu(action="expiring").pack())
            return await clients.extend_screen(services, ref, cancel_to=Menu(action="expiring").pack())
        from awgbot.bot.screens import admdevices as adm, bridge
        agent, who = bridge.get("agent"), bridge.get("who")
        if kind == "dev" and agent is not None and who is not None:
            # над агентом; устройство-шлюз (карточка слота) и вне события — прежняя сборка ниже
            found = await adm.card(agent, ref)
            if found is None:
                return None
            if not found.gateway:
                return adm.card_parts(found, panel._bot(services))
        if kind == "devices" and agent is not None and who is not None:
            return await adm.own_screen(agent, who, chat_id)
        if kind in ("dev", "gwdev"):
            from awgbot.bot.handlers.common import call
            dev = await call(services.db.get_device, ref)
            if dev is None:
                return None
            # gwdev — карточка устройства-шлюза, открытая нажатием в чате (помнит, откуда пришли)
            return await devices.device_card_parts(services, dev, chat_id if kind == "gwdev" else None)
        if kind == "devices":
            return await devices.my_devices_parts(services, chat_id)
        if kind == "online":
            return await panel.online_screen(services, chat_id)
        if kind == "expiring":
            return await panel.expiring_screen(services, chat_id)
        if kind == "unassigned":
            return await panel.unassigned_screen(services, chat_id)
        if kind == "traffic":
            return await panel.traffic_profiles_screen(services, chat_id)
        if kind == "traffic_dev":
            return await panel.traffic_devices_screen(services, ref, chat_id)
        if kind == "gw":
            if agent is not None:                     # карточка слота над агентом; вне события — прежняя сборка
                from awgbot.bot.handlers.settings import slotcards
                return await slotcards.card_screen(agent, ref, chat_id)
            return await panel.gateway_card_screen(services, ref, chat_id)
        if kind == "migration":
            return await panel.migration_overview_screen(services, chat_id)
        if kind == "migration_cl":
            return await panel.migration_client_screen(services, ref, chat_id)
        if kind == "gwedit":
            if agent is not None:
                from awgbot.bot.handlers.settings import slotcards
                return await slotcards.edit_screen(agent, ref)
            from awgbot.bot.handlers import settings as sh
            return await sh.gateway_edit_screen(services, ref)
        if kind == "upd":
            return await sections.screen("upd", roles.MAIN, services)
        if kind.startswith("set_"):
            # раздел настроек (set_<раздел>): «✖️ Отмена» под приглашением к
            # вводу возвращает его на место приглашения (ref — параметр
            # раздела, например слот); общие разделы — sections, ролевые — экраны роли
            return await sections.screen(kind[4:], roles.MAIN, services, str(ref or ""))
        return None
    if role == "client":
        from awgbot.bot.handlers import client as ch
        from awgbot.bot.screens import bridge, devices as dv
        agent, who = bridge.get("agent"), bridge.get("who")
        if kind in ("devices", "dev") and agent is not None and who is not None:
            # экран над агентом; вне события (обработчик позван напрямую) — прежняя сборка ниже
            return await (dv.list_screen(agent, who, chat_id) if kind == "devices" else dv.card_screen(agent, who, ref))
        if (kind in ("main", "sub") and agent is not None and who is not None
                and (client is None or dv.profile_of(who) == client.id)):
            # главная и «💳 Подписка» над агентом — того, кто в событии; чужой профиль — прежней сборкой
            from awgbot.bot.screens import home
            return await (home.main_parts(agent, who) if kind == "main" else home.sub_parts(agent, who))
        if kind == "main":
            return await ch.main_payload(services, client)
        if kind == "devices":
            return await ch.devices_payload(services, client, chat_id)
        if kind == "dev":
            from awgbot.bot.handlers.common import call, mine_or_held
            dev = await call(mine_or_held, services, client, ref)
            return None if dev is None else await ch.device_card_parts(services, client, dev)
        if kind == "sub":
            return await ch.sub_parts(services, client.id)
        if kind in ("rf", "sites"):
            return await _rf_screen(services, client, getattr(client, "id", 0), kind, chat_id, state)
        if kind == "guide":
            from awgbot.bot.handlers import guide as gh
            return await gh.connect_step0_payload(services, client, ref, chat_id)
        return None
    if role == "invited":
        from awgbot.bot.handlers import friend as fh
        from awgbot.bot.screens import bridge
        agent, who = bridge.get("agent"), bridge.get("who")
        if kind in ("main", "devices", "dev") and agent is not None and who is not None:
            # экраны гостя над агентом; вне события (обработчик позван напрямую) — прежняя сборка ниже
            from awgbot.bot.screens import held as hs
            if kind == "main":
                return await hs.main_parts(agent, who, bridge.get("event_from_user"))
            return await (hs.list_screen(agent, who, chat_id) if kind == "devices" else hs.card_screen(agent, who, ref))
        if kind == "main":
            return await fh.guest_main_payload(services, client)
        if kind == "devices":
            return await fh.devices_payload(services, client, chat_id)
        if kind == "dev":
            dev = await fh.held_one(services, client, ref)
            return None if dev is None else await fh.card_payload(services, dev)
        if kind in ("rf", "sites"):
            return await _rf_screen(services, client, getattr(client, "id", 0), kind, chat_id, state)
        if kind == "guide":
            from awgbot.bot.handlers import guide as gh
            return await gh.connect_step0_payload(services, client, ref, chat_id)
        return None
    return None


async def _rf_screen(services, client, ref: int, kind: str, chat_id: int, state):
    """«🇷🇺 РФ-доступ» и «📋 Свои сайты»: в событии — над агентом (страницу помнит чат смотрящего);
    вне события (обработчик позван напрямую) — прежняя сборка."""
    from awgbot.bot.screens import bridge
    agent, who = bridge.get("agent"), bridge.get("who")
    if agent is not None and who is not None:
        from awgbot.bot.screens import devices as dv, rfaccess as rf
        return await rf.screen(agent, who, ref, kind, chat_id or dv.account_of(who), state, bridge.bot_username())
    from awgbot.bot.handlers import routing as rt
    return await rt.screen_for(services, client, ref, kind, state)


__all__ = ["render", "with_note"]
