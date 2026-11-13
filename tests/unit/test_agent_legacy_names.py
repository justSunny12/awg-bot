"""Прежние имена маршрутизации, слотов сервера (линк), переезда профилей, копий, набора
обновлений и своей установки у `Services` после переезда тел в модули агента: каждое имя прежних
миксинов либо на месте, либо в закрытом перечне снятых; константы классов — прежних значений.

Перечни ниже сняты с прежних миксинов (`domain/services/routing/*`,
`domain/services/gateway_link/*`, `domain/migration/*`, `domain/backup/*` и
`domain/services/backups.py`, `domain/fleet/{state,plan,order,outside,server,rollback}.py`,
`domain/selfupdate/{core,gate,cache}.py`) до переезда разбором их классов и закреплены здесь
списком — тест к истории репозитория не обращается.

Цена ошибки: прежнее имя пропало молча — экран, планировщик или съёмка стенда,
зовущие его, падают `AttributeError` только на живом сервере, в той ветке, до
которой тесты не дошли; константа сменила значение — ключ состояния читается
под другим именем, и сервер после обновления «забывает» активный слот, удержание
или смену ключей посреди хода.
"""
from __future__ import annotations

import ipaddress

import pytest

from awgbot.domain.services import Services

pytestmark = pytest.mark.unit

# ── прежние имена: маршрутизация (routing/, routing/reconcile/) ──────────────
ROUTING = """
_RT_ANNOUNCED_KEY _RT_BOOT_KEY _RT_HOLD_KEY _RT_INFRA_ANNOUNCED _RT_INFRA_BAD _RT_LINK_IF _RT_LINK_KEY _RT_LISTS_KEY
_RT_LISTS_NEXT_KEY _RT_PEER_SLOT _RT_PRESEED_ASK _RT_PRESEED_BUDGET _RT_RETURN_BYTES _RT_SRC_BAD _RT_SRC_ERR
_RT_SRC_FAILS _RT_SRC_N _RT_SRC_RETRY_SECS _RT_SRC_SAID _RT_SRC_TRIES _RT_STANDBY_HANDSHAKE_MAX _RT_STANDBY_TIMEOUT
_RT_STREAK_KEY _RT_UP_STREAK _active_verdict _probe_slot _probe_slots _routing_apply _routing_cache
_routing_drop_orphan_sets _routing_note_source _routing_preseed _routing_read_cache _routing_src_key
_routing_src_said _routing_src_state _routing_stand_down _routing_startup_lines _routing_write_cache _rt_announce
_rt_bad_ticks _rt_dead _rt_decide _rt_effect_line _rt_fail_need _rt_failover_enabled _rt_idle_probe_interval
_rt_is_cold_start _rt_keys _rt_probe_targets _rt_rfpeer_tail _rt_set_active _rt_standby_interval
_rt_switch_interval_ok _rt_unavailable _rt_window _rt_window_push _rt_window_reset _rt_window_size _standby_forget
_standby_verdict _txt_rt_gw_down _txt_rt_gw_no_path _txt_rt_gw_up _txt_rt_standby_also_down _txt_rt_standby_down
_txt_rt_standby_up _txt_rt_switch_refused _txt_rt_switched reconcile_routing routing_add_domains routing_allowed_for
routing_available routing_clear_domains routing_client_visible routing_cold_start routing_device_counts
routing_devices routing_domains routing_engaged routing_grantable_clients routing_health_for_client
routing_infra_alerts routing_lent_out routing_link_ok routing_lists_info routing_liveness_tick routing_monitor_info
routing_probe routing_profile_on routing_provision routing_provisioned routing_remove_domain routing_source_alerts
routing_startup_warnings routing_status routing_update_lists set_routing_allowed set_routing_allowed_many
set_routing_device set_routing_devices
""".split()

# ── прежние имена: слоты сервера, линк (gateway_link/) ───────────────────────
LINK = """
SWITCH_WAIT_S _GW_BOT_ME_KEY _GW_DRIFT_MAX_LINES _GW_DRIFT_NOTIFIED_KEY _GW_NONCES_KEY _GW_PING_FAIL_TTL
_GW_PING_KEY _GW_PING_TTL _GW_TOKEN_ENV _I1_KEY _LANMAP_ERROR_KEY _LANMAP_TEXT_KEY _LAN_SUBNETS_MAX
_LEGACY_LINK_UNIT _LINK_UNIT_TEMPLATE _PRIVATE_NETS _REKEY_CANCEL_KEY _REKEY_KEY _REMOVED_KEEP_DAYS _REMOVED_KEY
_REMOVED_MAX _RT_ACTIVE_KEY _RT_SWITCHED_KEY _SYS_NET _TOKEN_PUSH_KEY _backup_event _ensure_gateway_policy _env_path
_gateway_switch _gw_admin_drift_lines _gw_bot_identity_cached _gw_cached _gw_card_link _gw_display _gw_display_h
_gw_drift_note _gw_drift_pending _gw_drift_text _gw_firewall_refresh _gw_link _gw_link_conf_path _gw_name
_gw_nonce_seen _gw_ping_forget _gw_slot _gw_slot_key _gw_ssh_allow _gw_token_env _gw_token_id _gw_virtual
_i1_blocked _i1_failed _i1_is_active _i1_none_note _i1_plan_save _lan_clash_reason _lan_env _lan_log_once _lan_split
_lan_table_ok _link_privkey _link_units_stale _rekey_cancel_queue _rekey_env _rekey_i1_for _rekey_notes _rekey_paths
_rekey_restarted _rekey_run _rekey_save _rekey_stage _removed_journal_add _run_link_script _slot_env _slot_forget
_smb_tunnel_after_remove active_gateway forget_gw_bot_token gateway_candidates gateway_claim gateway_client_i1
gateway_device_replace gateway_external_ip gateway_first_slot gateway_i1_line gateway_i1_plan gateway_i1_tick
gateway_link_i1 gateway_links_adopt gateway_next_slot gateway_peer_cards gateway_peer_nets gateway_peer_nets_info
gateway_peers_off gateway_ping gateway_ping_cached gateway_ping_failed_recently gateway_rekey gateway_rekey_abort
gateway_rekey_ack_in gateway_rekey_active gateway_rekey_cancel_done gateway_rekey_cancel_peek
gateway_rekey_cancel_take gateway_rekey_commit gateway_rekey_done_in gateway_rekey_go gateway_rekey_hello
gateway_rekey_next_body gateway_rekey_slots gateway_rekey_stage gateway_rekey_startup gateway_rekey_tick
gateway_remove gateway_resolver_addr gateway_screen_state gateway_set_label gateway_set_lan_mode
gateway_set_lan_subnets gateway_set_preferred gateway_slot_add gateway_slots_policy gateway_states gateway_switch
gateway_sync_link_ports gateway_token_check gateway_token_pushed gateway_token_replace gateway_token_slots
gateway_transit_links gateway_transit_slots gateway_trusted_ips gateway_units_migrate gateway_uplink_conf
gw_bot_identity gw_bot_identity_missing gw_bot_token gw_bundle_drift_notes gw_drift_view gw_token_env_info
lan_items_twinned lan_map_ensure lan_map_entries lan_map_startup lan_map_tick lan_map_up lan_off lan_space_card
lan_space_problem lan_twins preferred_gateway routing_admin_status rt_slots set_gw_bot_identity set_gw_bot_token
""".split()

# ── прежние имена: переезд профилей (domain/migration/) ──────────────────────
MIGRATION = """
_MIG_IF_CANDIDATES _PROMOTED_KEY _READY_ANNOUNCED _RESTART_KEY _birth_twin _finish_plan _free_subnet_prefix
_inherit_friend _is_live _migratable _migration_cancel_locked _migration_finish_locked _migration_start_locked
_owned_name _promote_migration_interface _prune_old_kernel_builds _retire_interface _rollback_prepared_interface
migration_available migration_blocked_reason migration_cancel migration_client_devices migration_client_progress
migration_dedup_twins migration_finish migration_finish_preview migration_generation_driven migration_greeting
migration_moved_devices migration_orphan_twins migration_overview migration_pending migration_prepare
migration_progress migration_ready_alerts migration_restart_done migration_restart_pending migration_running
migration_start migration_start_preview migration_state migration_watch pop_promoted_iface
""".split()

# ── прежние имена: резервные копии (domain/backup/, domain/services/backups.py) ──
BACKUP = """
KEEP_BACKUPS META_NAME PARTIAL_MARK RESTORE_DONE RESTORE_FAILED RESTORE_PENDING RESTORE_PLAN RESTORE_PRUNE
RESTORE_STASH_DIR RESTORE_STASH_TTL WAIT_KEY _BK_PASSPHRASE_KEY _build_backup_archive _keep_at _restore_plan
_restore_stash_dir _rotate_backups _wait _wait_bot _wait_ref _wait_save backup_caption backup_channel
backup_enc_kwargs backup_encryption_enabled backup_encryption_mode backup_event_covered backup_event_done
backup_event_mark backup_event_paths backup_event_take backup_extra backup_rekey_busy backup_role
backup_set_passphrase backup_slot_states build_backup_archive db_snapshot_bytes email_send_backup inspect_backup
launch_restore make_backup pop_restore_done pop_restore_failed_info prepare_restore prepare_restore_release
restore_done_pending restore_stash restore_stashed restore_unstash restore_wait_hello restore_wait_start
restore_wait_tick write_backup_archive
""".split()

# ── прежние имена: набор обновлений, ход вперёд (fleet/state, plan, order, outside) ──
FLEET = """
_FLEET_SLOT_KEY _fleet_command _fleet_commit _fleet_expect _fleet_expecting _fleet_forward _fleet_links_busy
_fleet_outside _fleet_outside_ack _fleet_wait_note _gw_agent_version fleet_ack fleet_card fleet_delivered
fleet_expect_view fleet_gateway_versions fleet_gateways fleet_gw_target fleet_hello fleet_needs_tick fleet_pick
fleet_plan fleet_progress fleet_release fleet_release_of fleet_release_set fleet_releases fleet_run fleet_run_plan
fleet_run_set fleet_running fleet_server_release_build fleet_server_step fleet_set_message fleet_slot fleet_slot_set
fleet_start fleet_target fleet_tick update_applied_note
""".split()

# ── прежние имена: своя установка (domain/selfupdate/) ──────────────────────
SELFUPDATE = """
_AVAILABLE_KEY _CHECKED_KEY _CHECK_INTERVAL_S _META_KEY _MUTE_KEY _NOTIFIED_KEY _RELEASES_KEY _UPD_REPORTS_KEY
_generation_ceiling _update_cached_releases _update_choose _update_decide _update_gate _update_gated _update_lock
_update_meta_cache _update_store _update_tl adopt_installed_digest apply_update clear_update_pending
confirm_applied_update mute_updates normalize_update_schedule pop_restart_wait pop_update_reports
remember_update_report restart_bot set_restart_wait unmute_updates update_available_tag update_block_reason
update_check update_check_note update_check_recent update_next update_scan update_scan_checked update_scan_failed
update_skipped update_to_notify updates_muted
""".split()

# ── прежние имена: шаг сервера над собой и откат набора (fleet/server, rollback) ──
FLEET_SERVER = """
_fleet_reserve_held _fleet_server_mark _fleet_server_revert_failed_run _fleet_server_wait fleet_on_start
fleet_rolled_pending fleet_server_act fleet_server_failed fleet_server_revert_failed fleet_server_settled
""".split()
FLEET_ROLLBACK = """
_fleet_backward _fleet_revert_answered _fleet_rollback_begin fleet_gw_retry fleet_retry
""".split()

# ── снятые имена: закрытые — при переезде, остальные — переходники, которых в приложении
#    не звал никто (вторым абзацем каждого перечня) ────────────────────────────────────
REMOVED_LINK = frozenset("""
_gateway_switch _gw_cached _removed_journal_add _smb_tunnel_after_remove _lan_clash_reason _gw_token_id
_gw_bot_identity_cached _rekey_cancel_queue _rekey_restarted _rekey_stage _rekey_notes _i1_blocked _i1_is_active
_i1_none_note _lan_split _lan_log_once _lan_table_ok
_GW_PING_TTL _GW_PING_FAIL_TTL

_gw_nonce_seen _i1_failed _i1_plan_save _rekey_env _rekey_i1_for _rekey_save gateway_client_i1 gateway_i1_plan
gateway_rekey_cancel_take gateway_remove gateway_set_label gateway_set_lan_mode gateway_set_lan_subnets
gateway_slots_policy gateway_token_check gateway_token_replace lan_map_entries lan_map_up
""".split())
REMOVED_MIGRATION = frozenset("""
_MIG_IF_CANDIDATES _PROMOTED_KEY _READY_ANNOUNCED _RESTART_KEY _finish_plan _free_subnet_prefix _inherit_friend
_is_live _migratable _migration_cancel_locked _migration_finish_locked _migration_start_locked _owned_name
_rollback_prepared_interface

migration_cancel migration_generation_driven migration_moved_devices migration_pending pop_promoted_iface
""".split())
REMOVED_BACKUP = frozenset("""
_BK_PASSPHRASE_KEY _build_backup_archive _keep_at _restore_plan _wait_save

_restore_stash_dir backup_role write_backup_archive
""".split())
REMOVED_FLEET = frozenset("""
_FLEET_SLOT_KEY _fleet_command _fleet_forward _fleet_outside _fleet_outside_ack _fleet_wait_note _gw_agent_version

_fleet_expect _fleet_expecting _fleet_links_busy fleet_expect_view fleet_gateways fleet_release_of fleet_server_step
fleet_set_message fleet_slot_set
""".split())
REMOVED_SELFUPDATE = frozenset("""
_update_choose _update_decide _update_gated _update_lock _update_tl

_update_store clear_update_pending mute_updates unmute_updates update_check
""".split())
REMOVED_FLEET_SERVER = frozenset("""
_fleet_reserve_held _fleet_server_revert_failed_run

fleet_server_revert_failed
""".split())
REMOVED_FLEET_ROLLBACK = frozenset("""
_fleet_revert_answered

_fleet_backward
""".split())
REMOVED_ROUTING = frozenset("""
_RT_PRESEED_ASK _RT_PRESEED_BUDGET _active_verdict _routing_drop_orphan_sets _routing_preseed _routing_src_said
_routing_src_state _routing_startup_lines _rt_is_cold_start _rt_rfpeer_tail _rt_set_active _standby_verdict
_txt_rt_gw_no_path _txt_rt_gw_up _txt_rt_standby_also_down _txt_rt_standby_up _txt_rt_switch_refused
""".split())

# ── константы классов прежних миксинов — прежние значения ────────────────────
CONSTANTS: dict[str, object] = {
    "SWITCH_WAIT_S": 2.0, "_GW_BOT_ME_KEY": "gw_bot_me", "_GW_DRIFT_MAX_LINES": 20,
    "_GW_DRIFT_NOTIFIED_KEY": "gw_drift_notified", "_GW_NONCES_KEY": "gw_claim_nonces",
    "_GW_PING_KEY": "routing_gw_ping", "_GW_TOKEN_ENV": "GW_BOT_TOKEN", "_I1_KEY": "gwlink_i1",
    "_LANMAP_ERROR_KEY": "lanmap_error", "_LANMAP_TEXT_KEY": "lanmap_text", "_LAN_SUBNETS_MAX": 64,
    "_LEGACY_LINK_UNIT": "/etc/systemd/system/awg-link.service",
    "_LINK_UNIT_TEMPLATE": "/etc/systemd/system/awg-link@.service",
    "_PRIVATE_NETS": tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")),
    "_REKEY_CANCEL_KEY": "gwlink_rekey_cancel", "_REKEY_KEY": "gwlink_rekey", "_REMOVED_KEEP_DAYS": 183,
    "_REMOVED_KEY": "gw_removed", "_REMOVED_MAX": 32, "_RT_ACTIVE_KEY": "routing_active_gateway",
    "_RT_ANNOUNCED_KEY": "routing_link_announced", "_RT_BOOT_KEY": "routing_host_boot_id",
    "_RT_HOLD_KEY": "routing_manual_hold", "_RT_INFRA_ANNOUNCED": "rt_infra_announced",
    "_RT_INFRA_BAD": "rt_infra_bad", "_RT_LINK_IF": "awglink", "_RT_LINK_KEY": "routing_link_ok",
    "_RT_LISTS_KEY": "routing_lists_updated_at", "_RT_LISTS_NEXT_KEY": "routing_lists_next", "_RT_PEER_SLOT": 29,
    "_RT_RETURN_BYTES": 4096, "_RT_SRC_BAD": "rt_src_bad2:", "_RT_SRC_ERR": "rt_src_err:",
    "_RT_SRC_FAILS": "rt_src_fails:", "_RT_SRC_N": "rt_src_n:", "_RT_SRC_RETRY_SECS": 300,
    "_RT_SRC_SAID": "rt_src_said:", "_RT_SRC_TRIES": 4, "_RT_STANDBY_HANDSHAKE_MAX": 180,
    "_RT_STANDBY_TIMEOUT": 2.0, "_RT_STREAK_KEY": "routing_link_up_streak",
    "_RT_SWITCHED_KEY": "routing_switched_at", "_RT_UP_STREAK": 3, "_SYS_NET": "/sys/class/net",
    "_TOKEN_PUSH_KEY": "gw_token_push",
    "KEEP_BACKUPS": 5, "META_NAME": "state/backup-meta.json", "PARTIAL_MARK": "-partial",
    "RESTORE_DONE": "restore-done.json", "RESTORE_FAILED": "restore-failed.json",
    "RESTORE_PENDING": "restore-pending.tgz.enc", "RESTORE_PLAN": "restore-pending.plan.json",
    "RESTORE_PRUNE": ".restore-prune", "RESTORE_STASH_DIR": "restore", "RESTORE_STASH_TTL": 3600,
    "WAIT_KEY": "restore_wait",
    "_AVAILABLE_KEY": "update_available_tag", "_CHECKED_KEY": "update_checked_at",
    "_CHECK_INTERVAL_S": {"day": 86400, "week": 7 * 86400, "month": 28 * 86400}, "_META_KEY": "update_meta",
    "_MUTE_KEY": "updates_muted", "_NOTIFIED_KEY": "update_notified_tag", "_RELEASES_KEY": "update_releases",
    "_UPD_REPORTS_KEY": "update_report_msgs", "update_scan_failed": False,
}


def test_the_lists_are_whole_and_do_not_overlap():
    """Перечни — разные миксины без общих имён; снятые взяты из прежних имён, а не придуманы."""
    assert len(ROUTING) == 101 and len(LINK) == 155 and len(MIGRATION) == 43, "перечень прежних имён обрезан"
    assert len(BACKUP) == 54, "перечень прежних имён копий обрезан"
    assert len(FLEET) == 40, "перечень прежних имён набора обрезан"
    assert len(SELFUPDATE) == 42, "перечень прежних имён своей установки обрезан"
    assert len(FLEET_SERVER) == 10 and len(FLEET_ROLLBACK) == 5, "перечень прежних имён шага сервера и отката обрезан"
    assert not set(ROUTING) & set(LINK) and not set(MIGRATION) & (set(ROUTING) | set(LINK))
    assert not set(BACKUP) & (set(ROUTING) | set(LINK) | set(MIGRATION))
    assert not set(FLEET) & (set(ROUTING) | set(LINK) | set(MIGRATION) | set(BACKUP))
    assert not set(SELFUPDATE) & (set(ROUTING) | set(LINK) | set(MIGRATION) | set(BACKUP) | set(FLEET))
    earlier = set(ROUTING) | set(LINK) | set(MIGRATION) | set(BACKUP) | set(FLEET) | set(SELFUPDATE)
    assert not set(FLEET_SERVER) & earlier and not set(FLEET_ROLLBACK) & (earlier | set(FLEET_SERVER))
    assert REMOVED_ROUTING <= set(ROUTING) and REMOVED_LINK <= set(LINK) and REMOVED_MIGRATION <= set(MIGRATION)
    assert REMOVED_BACKUP <= set(BACKUP) and REMOVED_FLEET <= set(FLEET) and REMOVED_SELFUPDATE <= set(SELFUPDATE)
    assert REMOVED_FLEET_SERVER <= set(FLEET_SERVER) and REMOVED_FLEET_ROLLBACK <= set(FLEET_ROLLBACK)


@pytest.mark.parametrize("name", sorted(set(ROUTING) - REMOVED_ROUTING) + sorted(set(LINK) - REMOVED_LINK)
                         + sorted(set(MIGRATION) - REMOVED_MIGRATION) + sorted(set(BACKUP) - REMOVED_BACKUP)
                         + sorted(set(FLEET) - REMOVED_FLEET) + sorted(set(SELFUPDATE) - REMOVED_SELFUPDATE)
                         + sorted(set(FLEET_SERVER) - REMOVED_FLEET_SERVER)
                         + sorted(set(FLEET_ROLLBACK) - REMOVED_FLEET_ROLLBACK))
def test_a_previous_name_is_still_on_services(name):
    """Экраны, планировщик, резерв и канал зовут эти имена у `Services` — пропажа одного
    роняет только свою ветку и только на живом сервере."""
    assert hasattr(Services, name), f"прежнее имя {name} пропало и не названо снятым"
    if name not in CONSTANTS:
        assert callable(getattr(Services, name)), f"{name} был методом, а стал значением"


@pytest.mark.parametrize("name", sorted(REMOVED_ROUTING | REMOVED_LINK | REMOVED_MIGRATION | REMOVED_BACKUP
                                        | REMOVED_FLEET | REMOVED_SELFUPDATE | REMOVED_FLEET_SERVER
                                        | REMOVED_FLEET_ROLLBACK))
def test_a_removed_closed_name_is_really_gone(name):
    """Снятое имя не должно жить параллельно телу модуля: оживший переходник с прежним
    телом разошёлся бы с модулем при первой правке."""
    assert not hasattr(Services, name), f"{name} назван снятым, а у Services есть"


@pytest.mark.parametrize("name", sorted(set(SELFUPDATE) - REMOVED_SELFUPDATE))
def test_a_previous_name_of_the_own_install_is_still_on_the_gateway(name):
    """Своя установка подмешана и в сервисы шлюза: итог после перезапуска, ступень
    по команде сервера, перезапуск."""
    from awgbot.domain.gateway import GatewayServices
    assert hasattr(GatewayServices, name), f"прежнее имя {name} пропало у шлюза"


@pytest.mark.parametrize("name", sorted(CONSTANTS))
def test_a_class_constant_keeps_its_value(name):
    """Ключи состояния и пороги читаются по прежним именам: другое значение — сервер после
    обновления не находит записанное прежней версией."""
    assert getattr(Services, name) == CONSTANTS[name], f"{name}: значение константы сменилось"
