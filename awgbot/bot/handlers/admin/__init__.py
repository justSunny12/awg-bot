"""
handlers/admin — роутер администратора: пакет роутеров по областям.

Управление профилями (создание пресетами с приглашением, продление с тумблером
остатка, «✏️ Изменить», удаление), выдача конфигов, статус сервера,
восстановление по присланной резервной копии, работа с устройствами без
профиля (перенос в профиль, удаление).

Снаружи пакет виден как один роутер `router` (имя «admin», фильтры роли на
сообщениях и колбэках), внутрь включены подроутеры:

  panel      панель, /start с deep-link'ами, онлайн, истекающие, без профиля,
             трафик списком, обновить статус
  clients    профили: список, карточка, создание, имя/лимиты/период/продление/удаление
  devices    устройства прежним слоем: старая «Выдать конфиг», сборки для реестра вне события
  devacts    устройства над клиентом агента: добавление профилю, перенос, удаление
  devcards   устройства над клиентом агента: свои, профиля, карточка, выдача, имя, лимит
  selfops    личные устройства админа (AdminSelfCB)
  blocks     ручные блокировки устройств и пользователей
  broadcast  объявления, в том числе с продлением

Порядок включения — порядок проверки фильтров. panel идёт ПЕРВЫМ: его
`admin_start` (CommandStart без ограничения по состоянию) обязан перехватывать
«/start» раньше любого FSM-обработчика ввода из остальных модулей; сторож — tests/smoke/test_admin_router_order.py.
"""

from aiogram import Router

from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers.admin import (blocks, broadcast, clients, devices, panel,
                                       selfops)
from awgbot.bot.handlers.admin import devacts
from awgbot.bot.handlers.admin import devcards
from awgbot.bot.handlers.admin.panel import (
    _panel_parts, restore_panel_after_restart,
    admin_start, admin_document, admin_expiring, admin_traffic_profiles, admin_online,
    unassigned_list, admin_main_menu, refresh_status, parse_link)
from awgbot.bot.handlers.admin.clients import (
    clients_list, profile_open, client_edit, add_client_start, add_client_name, add_client_limit,
    add_client_traffic, add_client_period, add_client_devs_preset, add_client_traffic_preset,
    edit_name_start, edit_name_apply, edit_limit_start, edit_limit_preset, edit_limit_apply,
    edit_client_traffic_start, edit_traffic_preset, edit_traffic_apply, regen_invite,
    client_delete_confirm, client_delete_apply, extend_start, extend_keep_toggle,
    extend_period_chosen, edit_period_start, edit_period_start_apply, edit_period_end_apply,
    edit_period_button, admin_resume_pause, admin_resume_pause_yes, notify_toggle,
    client_card_parts, client_edit_parts, clients_screen)
from awgbot.bot.handlers.admin.devices import admin_gen_for, device_card_parts, my_devices_parts
from awgbot.bot.handlers.admin.devacts import (
    admin_add_device_slot, admin_add_device_name, device_reassign_apply, device_reassign_slot_yes, admin_del_confirm)
from awgbot.bot.handlers.admin.devcards import (
    admin_menu_devices, admin_add_device_start, admin_client_devices, admin_dev_gen, admin_device_open,
    admin_device_connect_menu, device_reassign_start, device_reassign_slot_no, device_edit_name_start,
    device_edit_name_apply, edit_device_traffic_start, device_limit_preset, admin_del_ask)
from awgbot.bot.handlers.admin.selfops import self_devices, self_gen_pick, self_add_start, self_add_name
from awgbot.bot.sections.updates import menu as update_menu, mute as update_mute  # для тестов
from awgbot.bot.handlers.fleetacts import install as update_install  # для тестов
from awgbot.bot.handlers.admin.blocks import (
    admin_block_menu, admin_unblock_menu, admin_block_do, admin_unblock_do, admin_block_cancel)
from awgbot.bot.handlers.admin.broadcast import (
    broadcast_pick, broadcast_mode, broadcast_extend_toggle, broadcast_toggle, broadcast_toggle_all,
    broadcast_next, broadcast_days, broadcast_days_preset, broadcast_receive, broadcast_cancel_h,
    broadcast_send)

router = Router(name="admin")
router.message.filter(RoleFilter("admin"))
router.callback_query.filter(RoleFilter("admin"))

# panel — первым (см. докстринг модуля); остальные между собой по фильтрам не
# пересекаются, порядок — как шли секции в прежнем admin.py.
router.include_router(panel.router)
router.include_router(clients.router)
router.include_router(devices.router)
router.include_router(devacts.router)
router.include_router(devcards.router)
router.include_router(selfops.router)
router.include_router(blocks.router)
router.include_router(broadcast.router)

__all__ = [
    "router", "_panel_parts", "restore_panel_after_restart", "parse_link",
    "admin_start", "admin_document", "admin_expiring", "admin_traffic_profiles", "admin_online",
    "unassigned_list", "admin_main_menu", "refresh_status",
    "clients_list", "profile_open", "client_edit", "add_client_start", "add_client_name",
    "add_client_limit", "add_client_traffic", "add_client_period", "add_client_devs_preset",
    "add_client_traffic_preset", "edit_name_start", "edit_name_apply", "edit_limit_start",
    "edit_limit_preset", "edit_limit_apply", "edit_client_traffic_start", "edit_traffic_preset",
    "edit_traffic_apply", "regen_invite", "client_delete_confirm", "client_delete_apply",
    "extend_start", "extend_keep_toggle", "extend_period_chosen", "edit_period_start",
    "edit_period_start_apply", "edit_period_end_apply", "edit_period_button", "admin_resume_pause",
    "admin_resume_pause_yes", "notify_toggle",
    "client_card_parts", "client_edit_parts", "clients_screen",
    "admin_menu_devices", "admin_add_device_start", "admin_add_device_slot", "admin_add_device_name", "admin_gen_for",
    "admin_client_devices", "admin_dev_gen", "admin_device_open", "admin_device_connect_menu",
    "device_reassign_start", "device_reassign_apply", "device_reassign_slot_yes",
    "device_reassign_slot_no", "device_edit_name_start", "device_edit_name_apply",
    "edit_device_traffic_start", "device_limit_preset", "admin_del_ask", "admin_del_confirm",
    "device_card_parts", "my_devices_parts",
    "self_devices", "self_gen_pick", "self_add_start", "self_add_name",
    "admin_block_menu", "admin_unblock_menu", "admin_block_do", "admin_unblock_do", "admin_block_cancel",
    "broadcast_pick", "broadcast_mode", "broadcast_extend_toggle", "broadcast_toggle",
    "broadcast_toggle_all", "broadcast_next", "broadcast_days", "broadcast_days_preset",
    "broadcast_receive", "broadcast_cancel_h", "broadcast_send",
    "update_install", "update_menu", "update_mute"]
