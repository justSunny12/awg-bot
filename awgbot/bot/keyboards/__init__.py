"""
keyboards — инлайн-клавиатуры (aiogram). Callback-data берутся из callbacks.py.
Построители собирают разметку описанием через ui.rows (ряды как есть, хвосты
ui.back / ui.to_menu, сетка ui.grid, листание ui.paged); InlineKeyboardBuilder
не используется.

Пакет разрезан по экранам:

  common     reply-клавиатура, маркеры состояния, листание, да/нет, блокировки
  client     меню пользователя и гостя, карточка устройства, выдача, гайды, пауза
  admin      меню администратора, профили, период и лимиты пресетами,
             устройства без профиля, списки
  routing    условная маршрутизация и шлюз (сторона основного бота)
  settings   экран «⚙️ Настройки», обновления, переезд
  broadcast  объявления пользователям
  gateway    роль gateway (агент на шлюзе)
"""

from __future__ import annotations

from .common import (
    BTN_CANCEL, entry_tag, reply_hide, to_menu,
    append_hide_row, hide_only,
    block_unblock_reasons, cancel_input, confirm, select_all_button, notify_toggle, apply_row,
    device_limit_presets, device_limit_kb)
from .client import (
    client_main, client_devices, held_device_actions, lent_out_device_actions,
    block_device_confirm, guest_main, guest_devices, device_actions,
    PICK_DEVICE_PROMPT,
    GEN_ACTIONS, gen_kind, pick_device, issuable, confirm_transfer, help_menu,
    friend_finisher, guest_pick_device, confirm_delete_device,
    added_by_admin, unmanaged_device_dialog, guide_nav, guide_connect_method,
    guide_connect_done, guide_connect_devices, grace_offer, subscription_kb, pause_kb, client_device_limit_kb,
    add_device_kb, device_created_kb, invite_kb, issue_row, ADD_FROM_DEVICES)
from .admin import (
    admin_main, admin_devices, admin_clients, admin_client_actions,
    admin_client_device_list, unassigned_devices, reassign_targets, reassign_addslot,
    client_edit_kb, client_delete_confirm, client_delete_retry, presets_kb, devs_limit_kb, traffic_limit_kb,
    period_input_kb, resume_pause_kb,
    new_profile_devs_kb, new_profile_traffic_kb, period_kb, extend_forever_kb, block_kb,
    traffic_profiles_kb, expiring_kb, online_devices_kb,
    traffic_devices_kb, gateway_card_button, to_client_card, invite_menu, add_device_addslot, client_state_icon, DEVS_PRESETS, TRAFFIC_PRESETS)
from .settings import (
    settings_back, restart_now_or_later, restart_now, settings_server, private_dns_choices,
    private_dns_offer_kb, migration_prepare_confirm, migration_generation_pending,
    settings_firewall, ssh_port_finisher, settings_subs, migration_confirm, update_notify,
    migration_needed, update_done_menu, fleet_confirm, fleet_final)
from .routing import (
    routing_panel, routing_sites, routing_clear_confirm, gateways_kb, gateway_edit_kb, gateway_router_kb, routing_params_kb,
    gateway_choose_kind, gateway_pick, gateway_mark_confirm, gateway_new_confirm,
    gwjoin_message, gwjoin_cancel_confirm, gwjoin_final, gateway_same_confirm,
    gateway_remove_confirm, routing_disable_confirm, settings_routing_users, gateway_card,
    gateway_switch_confirm,
    gateway_lan_confirm, gateway_keys_confirm, gateway_keys_pick, gateway_token_pick, gateway_smb_confirm,
    gateway_token_input, gateway_bot_off_confirm, gateway_join_token_input)
from .broadcast import (
    broadcast_targets, broadcast_days_kb, broadcast_cancel, broadcast_confirm)
from .gateway import (
    gateway_panel_kb, gateway_cfg_question_kb, gateway_health_kb, gateway_transit_router_kb,
    gateway_confirm_kb, gateway_back_kb, gateway_transit_kb, lan_own_sorted, lan_own_tag, gateway_ssh_kb, gateway_ssh_port_finisher_kb)

__all__ = [
    "BTN_CANCEL", "entry_tag", "reply_hide", "to_menu",
    "append_hide_row", "hide_only",
    "block_unblock_reasons", "cancel_input", "confirm", "select_all_button", "apply_row", "notify_toggle",
    "device_limit_presets", "device_limit_kb", "client_main", "client_devices", "held_device_actions",
    "lent_out_device_actions", "block_device_confirm", "guest_main", "guest_devices",
    "device_actions", "PICK_DEVICE_PROMPT", "GEN_ACTIONS", "gen_kind", "pick_device", "issuable", "confirm_transfer", "help_menu", "friend_finisher", "guest_pick_device", "confirm_delete_device",
    "added_by_admin", "unmanaged_device_dialog", "guide_nav",
    "guide_connect_method", "guide_connect_done", "guide_connect_devices",
    "grace_offer", "subscription_kb", "pause_kb", "add_device_kb", "device_created_kb", "invite_kb", "issue_row",
    "ADD_FROM_DEVICES", "admin_main", "admin_devices", "client_edit_kb", "client_delete_confirm",
    "client_delete_retry", "presets_kb", "devs_limit_kb", "traffic_limit_kb", "period_input_kb", "resume_pause_kb",
    "new_profile_devs_kb", "new_profile_traffic_kb", "period_kb", "extend_forever_kb", "block_kb",
    "gateway_card_button", "to_client_card", "invite_menu", "add_device_addslot",
    "client_state_icon", "DEVS_PRESETS", "TRAFFIC_PRESETS", "broadcast_days_kb", "admin_clients",
    "admin_client_actions", "client_device_limit_kb",
    "admin_client_device_list", "unassigned_devices", "reassign_targets",
    "reassign_addslot", "traffic_profiles_kb", "expiring_kb",
    "online_devices_kb", "traffic_devices_kb",
    "settings_back", "restart_now_or_later", "restart_now",
    "settings_server", "private_dns_choices", "private_dns_offer_kb",
    "migration_prepare_confirm", "migration_generation_pending", "settings_firewall", "ssh_port_finisher",
    "settings_subs", "migration_confirm",
    "update_notify", "migration_needed",
    "update_done_menu", "fleet_confirm", "fleet_final", "routing_panel", "routing_sites", "routing_clear_confirm",
    "gateways_kb", "gateway_edit_kb", "gateway_router_kb", "routing_params_kb", "gateway_choose_kind", "gateway_pick", "gwjoin_message", "gwjoin_cancel_confirm", "gwjoin_final", "gateway_same_confirm",
    "gateway_mark_confirm", "gateway_new_confirm", "gateway_remove_confirm",
    "routing_disable_confirm", "settings_routing_users",
    "gateway_card", "gateway_switch_confirm", "gateway_lan_confirm", "gateway_keys_confirm", "gateway_keys_pick", "gateway_token_pick", "gateway_smb_confirm",
    "gateway_token_input", "gateway_bot_off_confirm", "gateway_join_token_input",
 "broadcast_targets", "broadcast_cancel",
    "broadcast_confirm", "gateway_panel_kb", "gateway_cfg_question_kb", "gateway_ssh_kb", "gateway_ssh_port_finisher_kb", "gateway_health_kb", "gateway_transit_router_kb",
    "gateway_confirm_kb",
    "gateway_back_kb", "gateway_transit_kb",
    "lan_own_sorted", "lan_own_tag", ]
