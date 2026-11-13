"""
handlers/gateway/ — бот шлюза (роль gateway, в чате только администратор).

Обработчики — над клиентом агента (договор шлюза `agent.gw`; экраны собирает bot/screens/gwbot):
home — роутер панели, /start, «🩺 Здоровье»; gwssh — «🛡 SSH-доступ» (порт, адреса, фильтр);
gwrepair — «🚑 Восстановить»; gwlan — «🔀 VPN-транзит» со своими списками и «🛜 Настройкой
роутера»; gwask — вопросы о документе с сервера AWG: ключи линка, аплинк, аккаунты
администратора, почта, настройки шлюза из бэкапа сервера («⏳ Ответить (N)», «⬅️ Оставить своё» /
«✅ Принять»). bundle — файлы в чате (бэкап и файлы конфигурации — отказ словами, сообщение
убирается: внутри ключи; бэкап сервера — серверу по каналу).

Без события чата (старт процесса, событие очереди, реестр экранов вне события) клиента агента в
руках нет — там прежняя сборка над сервисами процесса: panel (панель после перезапуска бота и
первая панель), ask (вопрос по событию очереди), sections и transit (ролевые разделы для общих
разделов и реестра экранов). Общие разделы «⚙️ Настроек» (уведомления, почта, мониторинг, сервис с
перезапусками) — в bot/sections со словарём GATEWAY.

Порядок регистрации обработчиков — прежний: /start, файл в чате, ввод порта, ввод адресов, ввод
доменов.
"""
from __future__ import annotations

import asyncio   # эталоны экранов подменяют asyncio через пакет (ожидание канала — мгновенно)


from ._router import router
from .panel import _BUNDLE_MAX_BYTES, _snapshot_max_age, _status, _panel, _panel_parts, restore_panel_after_restart, send_first_panel, _bot_username, panel_main_parts
from .home import gw_start, gw_panel, gw_refresh, gw_health, show_panel
from .sections import _ssh_section, _SECTIONS, _section, _render, _shared, _hooks
from .bundle import gw_bundle_document
from .gwssh import gw_ssh_section, gw_ssh_port_ask, gw_ssh_port_back, gw_ssh_port_received, gw_ssh_allow_ask, gw_ssh_allow_received, gw_ssh_action
from .gwrepair import gw_confirm, gw_execute
from .gwlan import LAN_DOMAINS_MAX, gw_transit, gw_transit_ask, gw_transit_domain_received, gw_transit_remove, gw_transit_router
from .transit import _own_info, _transit_screen
from .gwask import gw_cfg_ask, gw_cfg_answer
from .ask import show_cfg_question, show_question_event

__all__ = ["LAN_DOMAINS_MAX", "show_cfg_question", "show_question_event", "gw_cfg_ask", "gw_cfg_answer", "asyncio", "router", "_BUNDLE_MAX_BYTES", "_snapshot_max_age", "_status", "_panel", "_panel_parts", "panel_main_parts", "restore_panel_after_restart", "send_first_panel", "gw_start", "_bot_username", "gw_panel", "gw_refresh", "gw_health", "show_panel", "_ssh_section", "_SECTIONS", "_section", "_render", "_shared", "gw_ssh_section", "gw_bundle_document", "_hooks", "gw_ssh_port_ask", "gw_ssh_port_back", "gw_ssh_port_received", "gw_ssh_allow_ask", "gw_ssh_allow_received", "gw_ssh_action", "gw_confirm", "gw_execute", "_own_info", "_transit_screen", "gw_transit", "gw_transit_ask", "gw_transit_domain_received", "gw_transit_remove", "gw_transit_router"]
