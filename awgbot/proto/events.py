"""events.py — имена событий: что случилось, одним написанием везде.

Событие называют парой из закрытых списков: имя (`evt_<область>_<объект>_<факт>`)
и вариант — уточнение из перечня этого имени (у события без вариантов — пусто).
В журнале и тестах пара пишется через точку: `evt_gateway_update_failed.final`.
Имя — константа с тем же написанием: опечатка в месте выпуска падает при
импорте, а не теряется в строке.

Текста здесь нет: слова для человека рисует тот, кто событие показывает.

Файл — вывод генератора из каталога `events.toml` (`python -m tests.eventsgen`):
имя и варианты заводятся записью каталога, руками модуль не правят.

Договорная часть файла — перечень областей `AREAS` (первый сегмент имени после
`evt_`; в этом порядке идут области каталога) и подписи `problem`, `name`. Константы
имён (`evt_*`, `sig_*`) и таблица `CATALOG` «имя → варианты» — вывод генератора
из записей каталога, в договор отдельно не выписываются: их держит каталог.
"""
from __future__ import annotations

from typing import Final, Mapping

# области — первый сегмент имени после `evt_`; `upgrade42` — события переходного пакета 5.0.0
# (владелец записей — часть `upgrade42`; следующий выпуск снимает область вместе с пакетом)
AREAS: Final[tuple[str, ...]] = (
    "subscription",
    "traffic",
    "profile",
    "device",
    "interface",
    "firewall",
    "gateway",
    "regionalRouting",
    "lan",
    "dns",
    "softwareUpdate",
    "backup",
    "migration",
    "reservePair",
    "reserveSwitch",
    "reserveQuorum",
    "reserveJournal",
    "channel",
    "health",
    "service",
    "upgrade42",
)

# ── subscription ──────────────────────────────────────────────────────────────
evt_subscription_expired: Final = "evt_subscription_expired"
evt_subscription_expires_soon: Final = "evt_subscription_expires_soon"
evt_subscription_extended: Final = "evt_subscription_extended"
evt_subscription_grace_taken: Final = "evt_subscription_grace_taken"
evt_subscription_paused: Final = "evt_subscription_paused"
evt_subscription_period_changed: Final = "evt_subscription_period_changed"
evt_subscription_resumed: Final = "evt_subscription_resumed"

# ── traffic ───────────────────────────────────────────────────────────────────
evt_traffic_bonus_granted: Final = "evt_traffic_bonus_granted"
evt_traffic_limit_changed: Final = "evt_traffic_limit_changed"
evt_traffic_month_reset: Final = "evt_traffic_month_reset"
evt_traffic_quota_exceeded: Final = "evt_traffic_quota_exceeded"
evt_traffic_quota_warning: Final = "evt_traffic_quota_warning"

# ── profile ───────────────────────────────────────────────────────────────────
evt_profile_blocked: Final = "evt_profile_blocked"
evt_profile_guest_upgraded: Final = "evt_profile_guest_upgraded"
evt_profile_invite_activated: Final = "evt_profile_invite_activated"
evt_profile_terms_changed: Final = "evt_profile_terms_changed"
evt_profile_unblocked: Final = "evt_profile_unblocked"

# ── device ────────────────────────────────────────────────────────────────────
evt_device_added: Final = "evt_device_added"
evt_device_handed_over: Final = "evt_device_handed_over"
evt_device_reassigned: Final = "evt_device_reassigned"
evt_device_removed: Final = "evt_device_removed"

# ── interface ─────────────────────────────────────────────────────────────────
evt_interface_config_edited: Final = "evt_interface_config_edited"
evt_interface_foreign_peer_found: Final = "evt_interface_foreign_peer_found"
evt_interface_service_down: Final = "evt_interface_service_down"
evt_interface_service_stayed_down: Final = "evt_interface_service_stayed_down"
evt_interface_service_up: Final = "evt_interface_service_up"

# ── firewall ──────────────────────────────────────────────────────────────────
evt_firewall_applied_unconfirmed: Final = "evt_firewall_applied_unconfirmed"
evt_firewall_change_confirmed: Final = "evt_firewall_change_confirmed"
evt_firewall_rolled_back: Final = "evt_firewall_rolled_back"
evt_firewall_ssh_open_to_all: Final = "evt_firewall_ssh_open_to_all"
evt_firewall_ssh_port_followed: Final = "evt_firewall_ssh_port_followed"
evt_firewall_ssh_port_locked: Final = "evt_firewall_ssh_port_locked"

# ── gateway ───────────────────────────────────────────────────────────────────
evt_gateway_answer_awaited: Final = "evt_gateway_answer_awaited"
evt_gateway_bot_token_switched: Final = "evt_gateway_bot_token_switched"
evt_gateway_catchup_failed: Final = "evt_gateway_catchup_failed"
evt_gateway_caught_up: Final = "evt_gateway_caught_up"
evt_gateway_cfg_applied: Final = "evt_gateway_cfg_applied"
evt_gateway_cfg_rejected: Final = "evt_gateway_cfg_rejected"
evt_gateway_config_drift: Final = "evt_gateway_config_drift"
evt_gateway_config_drift_cleared: Final = "evt_gateway_config_drift_cleared"
evt_gateway_followed: Final = "evt_gateway_followed"
evt_gateway_installed: Final = "evt_gateway_installed"
evt_gateway_join_failed: Final = "evt_gateway_join_failed"
evt_gateway_join_progress: Final = "evt_gateway_join_progress"
evt_gateway_line_back: Final = "evt_gateway_line_back"
evt_gateway_line_other: Final = "evt_gateway_line_other"
evt_gateway_link_down: Final = "evt_gateway_link_down"
evt_gateway_link_i1_missing: Final = "evt_gateway_link_i1_missing"
evt_gateway_link_keys_failed: Final = "evt_gateway_link_keys_failed"
evt_gateway_link_keys_superseded: Final = "evt_gateway_link_keys_superseded"
evt_gateway_link_keys_switched: Final = "evt_gateway_link_keys_switched"
evt_gateway_link_keys_withdrawn: Final = "evt_gateway_link_keys_withdrawn"
evt_gateway_link_port_changed_outside: Final = "evt_gateway_link_port_changed_outside"
evt_gateway_link_up: Final = "evt_gateway_link_up"
evt_gateway_notices_unread: Final = "evt_gateway_notices_unread"
evt_gateway_plumbing_broken: Final = "evt_gateway_plumbing_broken"
evt_gateway_plumbing_restored: Final = "evt_gateway_plumbing_restored"
evt_gateway_question_closed: Final = "evt_gateway_question_closed"
evt_gateway_question_pending: Final = "evt_gateway_question_pending"
evt_gateway_rekey_declined: Final = "evt_gateway_rekey_declined"
evt_gateway_rekey_done: Final = "evt_gateway_rekey_done"
evt_gateway_rekey_expired: Final = "evt_gateway_rekey_expired"
evt_gateway_rekey_failed: Final = "evt_gateway_rekey_failed"
evt_gateway_reserve_move_failed: Final = "evt_gateway_reserve_move_failed"
evt_gateway_reverted: Final = "evt_gateway_reverted"
evt_gateway_ssh_port_followed: Final = "evt_gateway_ssh_port_followed"
evt_gateway_tg_route_healed: Final = "evt_gateway_tg_route_healed"
evt_gateway_tg_via_reserve: Final = "evt_gateway_tg_via_reserve"
evt_gateway_token_apply_failed: Final = "evt_gateway_token_apply_failed"
evt_gateway_transit_broken: Final = "evt_gateway_transit_broken"
evt_gateway_transit_lists_failed: Final = "evt_gateway_transit_lists_failed"
evt_gateway_transit_restored: Final = "evt_gateway_transit_restored"
evt_gateway_update_failed: Final = "evt_gateway_update_failed"
evt_gateway_updated: Final = "evt_gateway_updated"
evt_gateway_uplink_apply_failed: Final = "evt_gateway_uplink_apply_failed"
evt_gateway_uplink_declined: Final = "evt_gateway_uplink_declined"
evt_gateway_uplink_down: Final = "evt_gateway_uplink_down"
evt_gateway_uplink_emergency_applied: Final = "evt_gateway_uplink_emergency_applied"
evt_gateway_uplink_rollback_failed: Final = "evt_gateway_uplink_rollback_failed"
evt_gateway_uplink_rolled_back: Final = "evt_gateway_uplink_rolled_back"
evt_gateway_uplink_up: Final = "evt_gateway_uplink_up"
evt_gateway_users_moved_to_reserve: Final = "evt_gateway_users_moved_to_reserve"

# ── regionalRouting ───────────────────────────────────────────────────────────
evt_regionalRouting_access_granted: Final = "evt_regionalRouting_access_granted"
evt_regionalRouting_access_revoked: Final = "evt_regionalRouting_access_revoked"
evt_regionalRouting_apply_failed: Final = "evt_regionalRouting_apply_failed"
evt_regionalRouting_apply_restored: Final = "evt_regionalRouting_apply_restored"
evt_regionalRouting_gateway_switched: Final = "evt_regionalRouting_gateway_switched"
evt_regionalRouting_lists_source_restored: Final = "evt_regionalRouting_lists_source_restored"
evt_regionalRouting_lists_update_failed: Final = "evt_regionalRouting_lists_update_failed"
evt_regionalRouting_restored: Final = "evt_regionalRouting_restored"
evt_regionalRouting_standby_down: Final = "evt_regionalRouting_standby_down"
evt_regionalRouting_standby_up: Final = "evt_regionalRouting_standby_up"
evt_regionalRouting_unavailable: Final = "evt_regionalRouting_unavailable"

# ── dns ───────────────────────────────────────────────────────────────────────
evt_dns_admin_resolver_down: Final = "evt_dns_admin_resolver_down"
evt_dns_admin_resolver_restored: Final = "evt_dns_admin_resolver_restored"
evt_dns_private_offered: Final = "evt_dns_private_offered"
evt_dns_resolver_down: Final = "evt_dns_resolver_down"
evt_dns_resolver_restored: Final = "evt_dns_resolver_restored"

# ── softwareUpdate ────────────────────────────────────────────────────────────
evt_softwareUpdate_applied: Final = "evt_softwareUpdate_applied"
evt_softwareUpdate_available: Final = "evt_softwareUpdate_available"
evt_softwareUpdate_fleet_progress: Final = "evt_softwareUpdate_fleet_progress"
evt_softwareUpdate_install_aborted: Final = "evt_softwareUpdate_install_aborted"
evt_softwareUpdate_not_applied: Final = "evt_softwareUpdate_not_applied"
evt_softwareUpdate_prev_data_dropped: Final = "evt_softwareUpdate_prev_data_dropped"
evt_softwareUpdate_rolled_back: Final = "evt_softwareUpdate_rolled_back"

# ── backup ────────────────────────────────────────────────────────────────────
evt_backup_copy_relayed: Final = "evt_backup_copy_relayed"
evt_backup_done: Final = "evt_backup_done"
evt_backup_gateway_back: Final = "evt_backup_gateway_back"
evt_backup_gateway_not_back: Final = "evt_backup_gateway_not_back"
evt_backup_gateway_settings_not_returned: Final = "evt_backup_gateway_settings_not_returned"
evt_backup_gateway_settings_returned: Final = "evt_backup_gateway_settings_returned"
evt_backup_missed: Final = "evt_backup_missed"
evt_backup_partial: Final = "evt_backup_partial"
evt_backup_refused: Final = "evt_backup_refused"
evt_backup_restore_done: Final = "evt_backup_restore_done"
evt_backup_restore_failed: Final = "evt_backup_restore_failed"

# ── migration ─────────────────────────────────────────────────────────────────
evt_migration_device_moved: Final = "evt_migration_device_moved"
evt_migration_needed: Final = "evt_migration_needed"
evt_migration_promoted: Final = "evt_migration_promoted"
evt_migration_ready: Final = "evt_migration_ready"

# ── reservePair ───────────────────────────────────────────────────────────────
evt_reservePair_admin_changed: Final = "evt_reservePair_admin_changed"
evt_reservePair_admin_clash: Final = "evt_reservePair_admin_clash"
evt_reservePair_code_changed: Final = "evt_reservePair_code_changed"
evt_reservePair_direction_off: Final = "evt_reservePair_direction_off"
evt_reservePair_direction_on: Final = "evt_reservePair_direction_on"
evt_reservePair_gateway_link_down: Final = "evt_reservePair_gateway_link_down"
evt_reservePair_gateway_link_up: Final = "evt_reservePair_gateway_link_up"
evt_reservePair_gateways_all_down: Final = "evt_reservePair_gateways_all_down"
evt_reservePair_invite_progress: Final = "evt_reservePair_invite_progress"
evt_reservePair_own_address_differs: Final = "evt_reservePair_own_address_differs"
evt_reservePair_paired: Final = "evt_reservePair_paired"
evt_reservePair_peer_address_changed: Final = "evt_reservePair_peer_address_changed"
evt_reservePair_peer_down: Final = "evt_reservePair_peer_down"
evt_reservePair_peer_up: Final = "evt_reservePair_peer_up"
evt_reservePair_same_base: Final = "evt_reservePair_same_base"
evt_reservePair_unconfirmed: Final = "evt_reservePair_unconfirmed"
evt_reservePair_unpaired: Final = "evt_reservePair_unpaired"
evt_reservePair_zone_tools_failed: Final = "evt_reservePair_zone_tools_failed"

# ── reserveSwitch ─────────────────────────────────────────────────────────────
evt_reserveSwitch_dns_record_anomaly: Final = "evt_reserveSwitch_dns_record_anomaly"
evt_reserveSwitch_dns_record_back: Final = "evt_reserveSwitch_dns_record_back"
evt_reserveSwitch_dns_record_change_failed: Final = "evt_reserveSwitch_dns_record_change_failed"
evt_reserveSwitch_dns_record_confirmed: Final = "evt_reserveSwitch_dns_record_confirmed"
evt_reserveSwitch_dns_record_manual_needed: Final = "evt_reserveSwitch_dns_record_manual_needed"
evt_reserveSwitch_dns_record_unconfirmed: Final = "evt_reserveSwitch_dns_record_unconfirmed"
evt_reserveSwitch_dns_token_rotation_needed: Final = "evt_reserveSwitch_dns_token_rotation_needed"
evt_reserveSwitch_forced_home: Final = "evt_reserveSwitch_forced_home"
evt_reserveSwitch_forced_without_merge: Final = "evt_reserveSwitch_forced_without_merge"
evt_reserveSwitch_guest_took_over: Final = "evt_reserveSwitch_guest_took_over"
evt_reserveSwitch_hosting_ended: Final = "evt_reserveSwitch_hosting_ended"
evt_reserveSwitch_hosting_failed: Final = "evt_reserveSwitch_hosting_failed"
evt_reserveSwitch_hosting_refused: Final = "evt_reserveSwitch_hosting_refused"
evt_reserveSwitch_hosting_started: Final = "evt_reserveSwitch_hosting_started"
evt_reserveSwitch_kept: Final = "evt_reserveSwitch_kept"
evt_reserveSwitch_move_failed: Final = "evt_reserveSwitch_move_failed"
evt_reserveSwitch_move_progress: Final = "evt_reserveSwitch_move_progress"
evt_reserveSwitch_moved: Final = "evt_reserveSwitch_moved"
evt_reserveSwitch_peer_kept: Final = "evt_reserveSwitch_peer_kept"
evt_reserveSwitch_primary_back: Final = "evt_reserveSwitch_primary_back"
evt_reserveSwitch_return_failed: Final = "evt_reserveSwitch_return_failed"
evt_reserveSwitch_return_resumed: Final = "evt_reserveSwitch_return_resumed"
evt_reserveSwitch_returned: Final = "evt_reserveSwitch_returned"
evt_reserveSwitch_rf_peer_done: Final = "evt_reserveSwitch_rf_peer_done"
evt_reserveSwitch_rf_peer_in_use: Final = "evt_reserveSwitch_rf_peer_in_use"
evt_reserveSwitch_rf_transit_back: Final = "evt_reserveSwitch_rf_transit_back"
evt_reserveSwitch_rf_transit_lost: Final = "evt_reserveSwitch_rf_transit_lost"
evt_reserveSwitch_rf_transit_on: Final = "evt_reserveSwitch_rf_transit_on"
evt_reserveSwitch_user_moved: Final = "evt_reserveSwitch_user_moved"
evt_reserveSwitch_user_returned: Final = "evt_reserveSwitch_user_returned"

# ── reserveQuorum ─────────────────────────────────────────────────────────────
evt_reserveQuorum_code_needed: Final = "evt_reserveQuorum_code_needed"
evt_reserveQuorum_code_open_failed: Final = "evt_reserveQuorum_code_open_failed"
evt_reserveQuorum_code_window_closed: Final = "evt_reserveQuorum_code_window_closed"
evt_reserveQuorum_code_wrong: Final = "evt_reserveQuorum_code_wrong"
evt_reserveQuorum_enabled: Final = "evt_reserveQuorum_enabled"
evt_reserveQuorum_fenced: Final = "evt_reserveQuorum_fenced"
evt_reserveQuorum_take_blocked: Final = "evt_reserveQuorum_take_blocked"
evt_reserveQuorum_tie: Final = "evt_reserveQuorum_tie"
evt_reserveQuorum_tie_over: Final = "evt_reserveQuorum_tie_over"
evt_reserveQuorum_unfenced: Final = "evt_reserveQuorum_unfenced"

# ── reserveJournal ────────────────────────────────────────────────────────────
evt_reserveJournal_follow_ok: Final = "evt_reserveJournal_follow_ok"
evt_reserveJournal_follow_stalled: Final = "evt_reserveJournal_follow_stalled"
evt_reserveJournal_keep_write_failed: Final = "evt_reserveJournal_keep_write_failed"
evt_reserveJournal_open_gap: Final = "evt_reserveJournal_open_gap"
evt_reserveJournal_own_changes_lost: Final = "evt_reserveJournal_own_changes_lost"
evt_reserveJournal_primary_dropped: Final = "evt_reserveJournal_primary_dropped"
evt_reserveJournal_tail_moved: Final = "evt_reserveJournal_tail_moved"
evt_reserveJournal_tail_replaced: Final = "evt_reserveJournal_tail_replaced"
evt_reserveJournal_tail_self_failed: Final = "evt_reserveJournal_tail_self_failed"
evt_reserveJournal_wait_dropped: Final = "evt_reserveJournal_wait_dropped"

# ── channel ───────────────────────────────────────────────────────────────────
evt_channel_at_primary: Final = "evt_channel_at_primary"
evt_channel_foreign_owner: Final = "evt_channel_foreign_owner"
evt_channel_guest_not_answering: Final = "evt_channel_guest_not_answering"
evt_channel_guest_webhook_restored: Final = "evt_channel_guest_webhook_restored"
evt_channel_guest_webhook_stalled: Final = "evt_channel_guest_webhook_stalled"
evt_channel_handed: Final = "evt_channel_handed"
evt_channel_pool_core_lost: Final = "evt_channel_pool_core_lost"
evt_channel_pool_ok: Final = "evt_channel_pool_ok"
evt_channel_pool_stale: Final = "evt_channel_pool_stale"
evt_channel_reserve_hold_removed: Final = "evt_channel_reserve_hold_removed"
evt_channel_take_stuck: Final = "evt_channel_take_stuck"
evt_channel_taken: Final = "evt_channel_taken"
evt_channel_webhook_restored: Final = "evt_channel_webhook_restored"
evt_channel_webhook_stalled: Final = "evt_channel_webhook_stalled"

# ── health ────────────────────────────────────────────────────────────────────
evt_health_gateway_load_high: Final = "evt_health_gateway_load_high"
evt_health_gateway_load_recovered: Final = "evt_health_gateway_load_recovered"
evt_health_host_rebooted: Final = "evt_health_host_rebooted"
evt_health_kernel_module_missing: Final = "evt_health_kernel_module_missing"
evt_health_kernel_module_restored: Final = "evt_health_kernel_module_restored"
evt_health_overheat: Final = "evt_health_overheat"
evt_health_overheat_cleared: Final = "evt_health_overheat_cleared"
evt_health_power_low: Final = "evt_health_power_low"
evt_health_power_restored: Final = "evt_health_power_restored"
evt_health_resource_high: Final = "evt_health_resource_high"
evt_health_resource_recovered: Final = "evt_health_resource_recovered"
evt_health_startup_remarks: Final = "evt_health_startup_remarks"

# ── service ───────────────────────────────────────────────────────────────────
evt_service_action_log_trimmed: Final = "evt_service_action_log_trimmed"
evt_service_admin_access_changed: Final = "evt_service_admin_access_changed"
evt_service_settings_refused: Final = "evt_service_settings_refused"

# ── upgrade42 ─────────────────────────────────────────────────────────────────
evt_upgrade42_back: Final = "evt_upgrade42_back"
evt_upgrade42_broken: Final = "evt_upgrade42_broken"
evt_upgrade42_done: Final = "evt_upgrade42_done"
evt_upgrade42_erased: Final = "evt_upgrade42_erased"
evt_upgrade42_failed: Final = "evt_upgrade42_failed"
evt_upgrade42_gateway: Final = "evt_upgrade42_gateway"
evt_upgrade42_invite: Final = "evt_upgrade42_invite"
evt_upgrade42_progress: Final = "evt_upgrade42_progress"
evt_upgrade42_returning: Final = "evt_upgrade42_returning"

# ── сигналы: gateway ──────────────────────────────────────────────────────────
sig_gateway_tg_path: Final = "sig_gateway_tg_path"

# ── сигналы: access ───────────────────────────────────────────────────────────
sig_access_changed: Final = "sig_access_changed"

# ── сигналы: reserve ──────────────────────────────────────────────────────────
sig_reserve_gate_changed: Final = "sig_reserve_gate_changed"

# ── сигналы: settings ─────────────────────────────────────────────────────────
sig_settings_changed: Final = "sig_settings_changed"

# ── сигналы: telegram ─────────────────────────────────────────────────────────
sig_telegram_want_changed: Final = "sig_telegram_want_changed"

# имя события → его варианты (пусто — вариантов нет); сигналов здесь нет
CATALOG: Final[Mapping[str, tuple[str, ...]]] = {
    evt_subscription_expired: (),
    evt_subscription_expires_soon: ("plain", "grace_offer"),
    evt_subscription_extended: ("dated", "forever"),
    evt_subscription_grace_taken: (),
    evt_subscription_paused: (),
    evt_subscription_period_changed: (),
    evt_subscription_resumed: ("auto", "email_code", "by_admin", "by_owner"),
    evt_traffic_bonus_granted: (),
    evt_traffic_limit_changed: (),
    evt_traffic_month_reset: (),
    evt_traffic_quota_exceeded: ("admin_device", "device", "handed_device", "admin_profile", "profile", "profile_no_bonus"),
    evt_traffic_quota_warning: ("device", "profile"),
    evt_profile_blocked: ("device_by_admin", "device_by_owner", "device_by_holder", "profile_by_admin"),
    evt_profile_guest_upgraded: (),
    evt_profile_invite_activated: ("plain", "guest_upgraded"),
    evt_profile_terms_changed: ("device_limit",),
    evt_profile_unblocked: ("device_by_holder", "device", "profile"),
    evt_device_added: ("by_admin",),
    evt_device_handed_over: (),
    evt_device_reassigned: ("to", "to_with_slot", "from", "holder"),
    evt_device_removed: ("by_holder", "by_admin", "profile_deleted", "by_owner"),
    evt_interface_config_edited: ("noted", "restored"),
    evt_interface_foreign_peer_found: ("quarantined", "taken"),
    evt_interface_service_down: (),
    evt_interface_service_stayed_down: ("loud", "calm"),
    evt_interface_service_up: (),
    evt_firewall_applied_unconfirmed: (),
    evt_firewall_change_confirmed: (),
    evt_firewall_rolled_back: ("expired", "cut", "cancelled"),
    evt_firewall_ssh_open_to_all: (),
    evt_firewall_ssh_port_followed: ("server",),
    evt_firewall_ssh_port_locked: (),
    evt_gateway_answer_awaited: ("uplink", "mail", "admin", "link", "keep"),
    evt_gateway_bot_token_switched: (),
    evt_gateway_catchup_failed: ("retry", "final"),
    evt_gateway_caught_up: (),
    evt_gateway_cfg_applied: (),
    evt_gateway_cfg_rejected: (),
    evt_gateway_config_drift: (),
    evt_gateway_config_drift_cleared: (),
    evt_gateway_followed: ("up",),
    evt_gateway_installed: (),
    evt_gateway_join_failed: ("expired", "stuck", "stale", "revert_failed"),
    evt_gateway_join_progress: ("issued", "connected", "reconnected", "two_hosts", "wrong_code", "accepted", "linked", "done", "refused_release", "closed"),
    evt_gateway_line_back: (),
    evt_gateway_line_other: ("gateway", "server"),
    evt_gateway_link_down: ("loud", "calm"),
    evt_gateway_link_i1_missing: (),
    evt_gateway_link_keys_failed: (),
    evt_gateway_link_keys_superseded: (),
    evt_gateway_link_keys_switched: (),
    evt_gateway_link_keys_withdrawn: ("cancelled", "expired"),
    evt_gateway_link_port_changed_outside: (),
    evt_gateway_link_up: (),
    evt_gateway_notices_unread: (),
    evt_gateway_plumbing_broken: (),
    evt_gateway_plumbing_restored: (),
    evt_gateway_question_closed: (),
    evt_gateway_question_pending: (),
    evt_gateway_rekey_declined: (),
    evt_gateway_rekey_done: (),
    evt_gateway_rekey_expired: (),
    evt_gateway_rekey_failed: ("not_raised", "commit_failed", "timeout", "restart", "refused"),
    evt_gateway_reserve_move_failed: (),
    evt_gateway_reverted: (),
    evt_gateway_ssh_port_followed: ("followed", "reassert_failed"),
    evt_gateway_tg_route_healed: (),
    evt_gateway_tg_via_reserve: (),
    evt_gateway_token_apply_failed: (),
    evt_gateway_transit_broken: (),
    evt_gateway_transit_lists_failed: (),
    evt_gateway_transit_restored: (),
    evt_gateway_update_failed: ("fleet", "retry", "final"),
    evt_gateway_updated: (),
    evt_gateway_uplink_apply_failed: ("refused", "reverted", "revert_failed"),
    evt_gateway_uplink_declined: (),
    evt_gateway_uplink_down: (),
    evt_gateway_uplink_emergency_applied: (),
    evt_gateway_uplink_rollback_failed: ("interrupted", "deferred"),
    evt_gateway_uplink_rolled_back: ("interrupted", "deferred"),
    evt_gateway_uplink_up: (),
    evt_gateway_users_moved_to_reserve: ("dead", "seen"),
    evt_regionalRouting_access_granted: (),
    evt_regionalRouting_access_revoked: (),
    evt_regionalRouting_apply_failed: (),
    evt_regionalRouting_apply_restored: (),
    evt_regionalRouting_gateway_switched: (),
    evt_regionalRouting_lists_source_restored: (),
    evt_regionalRouting_lists_update_failed: ("down", "gone", "empty"),
    evt_regionalRouting_restored: ("gateway_up",),
    evt_regionalRouting_standby_down: (),
    evt_regionalRouting_standby_up: (),
    evt_regionalRouting_unavailable: ("switch_refused", "no_path", "gateway_down", "line"),
    evt_dns_admin_resolver_down: (),
    evt_dns_admin_resolver_restored: (),
    evt_dns_private_offered: (),
    evt_dns_resolver_down: ("unit_inactive", "no_answer"),
    evt_dns_resolver_restored: (),
    evt_softwareUpdate_applied: (),
    evt_softwareUpdate_available: (),
    evt_softwareUpdate_fleet_progress: ("started", "step", "rolling_back", "done", "rolled_back", "rollback_failed"),
    evt_softwareUpdate_install_aborted: ("partial", "reverted", "reverted_with_data"),
    evt_softwareUpdate_not_applied: (),
    evt_softwareUpdate_prev_data_dropped: (),
    evt_softwareUpdate_rolled_back: (),
    evt_backup_copy_relayed: (),
    evt_backup_done: (),
    evt_backup_gateway_back: (),
    evt_backup_gateway_not_back: ("empty_server", "same_link"),
    evt_backup_gateway_settings_not_returned: (),
    evt_backup_gateway_settings_returned: (),
    evt_backup_missed: (),
    evt_backup_partial: (),
    evt_backup_refused: (),
    evt_backup_restore_done: (),
    evt_backup_restore_failed: (),
    evt_migration_device_moved: (),
    evt_migration_needed: ("interface_pending", "ready"),
    evt_migration_promoted: (),
    evt_migration_ready: (),
    evt_reservePair_admin_changed: (),
    evt_reservePair_admin_clash: (),
    evt_reservePair_code_changed: ("renewed", "gateway_removed", "gateway_replaced", "restored"),
    evt_reservePair_direction_off: (),
    evt_reservePair_direction_on: (),
    evt_reservePair_gateway_link_down: (),
    evt_reservePair_gateway_link_up: (),
    evt_reservePair_gateways_all_down: (),
    evt_reservePair_invite_progress: ("waiting", "connected", "wrong", "expired", "refused", "refused_release"),
    evt_reservePair_own_address_differs: ("pair", "gateway"),
    evt_reservePair_paired: (),
    evt_reservePair_peer_address_changed: (),
    evt_reservePair_peer_down: (),
    evt_reservePair_peer_up: (),
    evt_reservePair_same_base: (),
    evt_reservePair_unconfirmed: (),
    evt_reservePair_unpaired: (),
    evt_reservePair_zone_tools_failed: (),
    evt_reserveSwitch_dns_record_anomaly: ("missing", "multiple", "foreign"),
    evt_reserveSwitch_dns_record_back: (),
    evt_reserveSwitch_dns_record_change_failed: ("provider_refused", "own_address_unknown", "fact_timeout", "manual"),
    evt_reserveSwitch_dns_record_confirmed: (),
    evt_reserveSwitch_dns_record_manual_needed: ("back", "move", "forced"),
    evt_reserveSwitch_dns_record_unconfirmed: (),
    evt_reserveSwitch_dns_token_rotation_needed: (),
    evt_reserveSwitch_forced_home: ("journal", "replica"),
    evt_reserveSwitch_forced_without_merge: (),
    evt_reserveSwitch_guest_took_over: ("rf", "code", "dead"),
    evt_reserveSwitch_hosting_ended: (),
    evt_reserveSwitch_hosting_failed: ("zone_gone", "blocked", "launch_failed", "aborted"),
    evt_reserveSwitch_hosting_refused: (),
    evt_reserveSwitch_hosting_started: ("button", "rf", "code", "dead"),
    evt_reserveSwitch_kept: ("relaunch", "record", "serve"),
    evt_reserveSwitch_move_failed: ("released", "not_released"),
    evt_reserveSwitch_move_progress: ("data", "key", "raising", "record", "handing", "handed"),
    evt_reserveSwitch_moved: ("button", "rf", "code", "dead"),
    evt_reserveSwitch_peer_kept: ("relaunch", "record", "serve", "tg"),
    evt_reserveSwitch_primary_back: ("auto", "manual"),
    evt_reserveSwitch_return_failed: ("retry", "final"),
    evt_reserveSwitch_return_resumed: ("with_bot", "vpn_only"),
    evt_reserveSwitch_returned: (),
    evt_reserveSwitch_rf_peer_done: (),
    evt_reserveSwitch_rf_peer_in_use: (),
    evt_reserveSwitch_rf_transit_back: (),
    evt_reserveSwitch_rf_transit_lost: (),
    evt_reserveSwitch_rf_transit_on: (),
    evt_reserveSwitch_user_moved: ("rf", "plain"),
    evt_reserveSwitch_user_returned: (),
    evt_reserveQuorum_code_needed: ("at_primary", "at_reserve", "at_reserve_same"),
    evt_reserveQuorum_code_open_failed: (),
    evt_reserveQuorum_code_window_closed: ("taken", "link", "seen", "quorum"),
    evt_reserveQuorum_code_wrong: (),
    evt_reserveQuorum_enabled: (),
    evt_reserveQuorum_fenced: (),
    evt_reserveQuorum_take_blocked: ("manual_dns",),
    evt_reserveQuorum_tie: ("candidate", "leader"),
    evt_reserveQuorum_tie_over: ("moved", "stayed", "fenced"),
    evt_reserveQuorum_unfenced: (),
    evt_reserveJournal_follow_ok: (),
    evt_reserveJournal_follow_stalled: (),
    evt_reserveJournal_keep_write_failed: ("no_space", "io"),
    evt_reserveJournal_open_gap: (),
    evt_reserveJournal_own_changes_lost: (),
    evt_reserveJournal_primary_dropped: (),
    evt_reserveJournal_tail_moved: ("crash", "c9", "self", "rearm", "open"),
    evt_reserveJournal_tail_replaced: ("crash", "c9", "self", "rearm", "open"),
    evt_reserveJournal_tail_self_failed: (),
    evt_reserveJournal_wait_dropped: (),
    evt_channel_at_primary: (),
    evt_channel_foreign_owner: (),
    evt_channel_guest_not_answering: (),
    evt_channel_guest_webhook_restored: (),
    evt_channel_guest_webhook_stalled: (),
    evt_channel_handed: (),
    evt_channel_pool_core_lost: (),
    evt_channel_pool_ok: (),
    evt_channel_pool_stale: (),
    evt_channel_reserve_hold_removed: (),
    evt_channel_take_stuck: (),
    evt_channel_taken: (),
    evt_channel_webhook_restored: (),
    evt_channel_webhook_stalled: (),
    evt_health_gateway_load_high: ("cpu", "ram", "disk"),
    evt_health_gateway_load_recovered: ("cpu", "ram", "disk"),
    evt_health_host_rebooted: ("server", "gateway"),
    evt_health_kernel_module_missing: (),
    evt_health_kernel_module_restored: (),
    evt_health_overheat: (),
    evt_health_overheat_cleared: (),
    evt_health_power_low: (),
    evt_health_power_restored: (),
    evt_health_resource_high: ("cpu", "ram", "disk"),
    evt_health_resource_recovered: ("cpu", "ram", "disk"),
    evt_health_startup_remarks: (),
    evt_service_action_log_trimmed: (),
    evt_service_admin_access_changed: ("added", "replaced"),
    evt_service_settings_refused: ("start", "edit"),
    evt_upgrade42_back: ("server_snap", "gw_snap", "gw_none", "server_failed"),
    evt_upgrade42_broken: (),
    evt_upgrade42_done: (),
    evt_upgrade42_erased: (),
    evt_upgrade42_failed: (),
    evt_upgrade42_gateway: ("updated", "failed", "self_returned"),
    evt_upgrade42_invite: ("told", "silent", "acceptor"),
    evt_upgrade42_progress: ("running", "returning", "done"),
    evt_upgrade42_returning: (),
}


def problem(kind: str, variant: str = "") -> str | None:
    """Чем пара не из каталога: `kind` — имени события нет, `variant` — у имени нет такого
    варианта; `None` — пара из каталога. Сигнал (`sig_*`) парой события не называется — для
    него `kind`: его имя — константа этого файла, проверка выпуска — у очереди событий."""
    variants = CATALOG.get(kind)
    if variants is None:
        return "kind"
    if variant and variant not in variants:
        return "variant"
    return None


def name(kind: str, variant: str = "") -> str:
    """Запись пары для журнала и тестов: `kind` или `kind.variant`."""
    return f"{kind}.{variant}" if variant else kind


__all__ = ["AREAS", "CATALOG", "name", "problem"]
