"""state.py — имена ключей состояния (`server_state`), которые пишет или числит в реестрах код 4.2.0, по ролям.

Форма — имя с параметрами в угловых скобках, параметр совпадает только целиком: `gwlink_snap_<N>` не накрывает
`gwlink_snap_at_2`, `rt_src_bad2:<fp>` — не `rt_src_bad3:…`. Следы выпусков до 4.2.0 — отдельно (`legacy.py`).
Что куда переносится — не здесь.
"""
from __future__ import annotations

import re
from typing import Final, Iterable, Mapping, NamedTuple

from . import Role
from .legacy import LEGACY

# параметр → чем он бывает
PARAMS: Final[Mapping[str, str]] = {
    "N": "[1-9][0-9]*",                                        # номер слота
    "fp": "[0-9a-f]{12}",                                      # отпечаток источника списков
    "chat": "-?[0-9]+",
    "mid": "[0-9]+",
    "snap": "[a-z0-9]{10}",                                    # ключ снимка списка
    "r": "cpu|ram|disk",
    "s": "link|egress|plumbing|lan|kernels|power|temp",        # серия монитора шлюза
}

_BOTH: Final = (
    "db_line", "nav_history:<chat>", "list_snap:<snap>", "list_snap:m:<chat>:<mid>", "host_boot_id",
    "email_login", "email_password", "email_check", "backup_passphrase", "backup_key", "last_backup",
    "updates_muted", "update_notified_tag", "update_pending", "update_available_tag", "update_meta",
    "update_releases", "update_installed_digest", "update_installed_digest_prev", "update_report_msgs", "restart_wait",
)
_SERVER: Final = (
    "bot_identity", "fleet_target", "fleet_release", "gwupd_<N>",
    "backup_nokey_noticed", "backup_event_due", "backup_event_file", "restore_wait",
    "migration_state", "migration_ready_announced", "awg_promoted_iface", "awg_restart_needed",
    "admin_bootstrap_device", "rf_acct_gen", "rf_acct_error", "rf_month_rx", "rf_month_tx", "rf_total_sample",
    "online_count", "online_polled_at", "last_monthly_reset",
    "host_metrics", "res_hi_<r>", "res_lo_<r>", "res_alert_<r>", "server_ok_view", "service_started_at",
    "last_server_ok", "service_down_since", "service_alert_sent",
    "private_dns_decision", "resolver_alerted", "resolver_failed_once", "admin_dns_alert", "admin_dns_failed_once",
    "routing_gw_<N>_up_streak", "routing_gw_<N>_announced", "routing_gw_<N>_down_since",
    "routing_link_up_streak", "routing_link_announced", "routing_link_ok",
    "rt_src_n:<fp>", "rt_src_bad2:<fp>", "rt_src_err:<fp>", "rt_src_fails:<fp>", "rt_src_said:<fp>",
    "routing_active_gateway", "routing_manual_hold", "routing_switched_at", "routing_lists_next",
    "routing_lists_updated_at", "routing_host_boot_id", "routing_host_boot_at", "rt_infra_bad", "rt_infra_announced",
    "gwlink_lan_feeds_at", "gwlink_lan_feeds_miss", "gwlink_lan_feeds_checked", "gwlink_own_lists",
    "ssh_open_unresolved_seen", "ssh_port_drift_seen", "legacy_ssh_gate_removed",
    "gw_removed", "gw_chport_cur", "gw_chport_prev", "gw_claim_nonces", "gw_i1_none_told",
    "lanmap_text", "lanmap_error", "smb_tunnel_applied",
    "gwcfg_gen_<N>", "gwcfg_hash_<N>", "gwcfg_ack_<N>", "gwcfg_backup_q_nudged_<N>", "gwcfg_link_err_<N>",
    "gwcfg_uplink_err_<N>", "gwcfg_env_err_<N>", "gwcfg_uplink_declined_told_<N>", "gwcfg_token_failed_told_<N>",
    "gwlink_session_<N>", "gwlink_seen_<N>", "gwlink_snap_<N>", "gwlink_snap_rev_<N>", "gwlink_snap_at_<N>",
    "gwlink_snap_ts_<N>", "gwlink_error_<N>", "gwlink_caps_<N>", "gwlink_lists_<N>", "gwlink_svc_<N>",
    "gwlink_peer_svc_<N>", "gwlink_own_upto_<N>", "gwlink_own_ack_<N>", "gwlink_own_rej_<N>", "gwlink_own_cap_<N>",
    "gwlink_ack_<N>", "gwlink_applied_<N>", "gwlink_bundle_msg_<N>", "gwlink_rekey_<N>", "gwlink_rekey_cancel_<N>",
    "gwlink_i1_<N>", "gw_drift_notified_<N>", "gw_bot_me_<N>", "gw_token_push_<N>", "gw_link_port_hand_<N>",
    "gw_join_<N>", "routing_gw_ping_<N>", "gwkeep_<N>",
    "rsv_invite", "rsv_peer_state", "rsv_out", "rsv_in", "rsv_poll", "rsv_keys", "rsv_view", "rsv_pkg_due",
    "rsv_pkg_sent", "rsv_pkg_in", "rsv_peer_admin", "rsv_guest_links", "rsv_gw_links", "rsv_traffic", "rsv_dns",
    "rsv_record_watch", "rsv_follow", "rsv_jrn_out", "rsv_jrn_in", "rsv_tail", "rsv_tail_done", "rsv_c9",
    "rsv_quorum", "rsv_probes", "rsv_qkeys", "rsv_qlog", "rsv_rfpeer", "rsv_merged_gen", "rsv_tail_keys",
    "move_notified",
)
_GATEWAY: Final = (
    "gw_traffic", "gw_keep_traffic_got", "gw_bundle_issued_at",
    "gwlink_role", "gwlink_standby", "gwlink_slot_name", "gwlink_server_bot", "gwlink_server_version",
    "gwlink_lan_virtual", "gwlink_server_caps", "gwcfg_ack_pending", "gw_upd", "gw_upd_ack",
    "gw_own_nudge", "gw_peer_svc_nudge", "gw_ssh_port_seen", "gw_lan_counters", "gw_lan_lists_fails",
    "gwlink_lists_hash", "gwlink_lists_at", "gwlink_lists_confirmed",
    "gw_own_base", "gw_own_pending", "gw_own_fp", "gw_own_defer", "gw_own_err", "gw_own_rej",
    "gw_svc_local", "gw_peer_svc", "gw_peer_svc_pending", "gw_peer_svc_err",
    "gwcfg_gen", "gwcfg_hash", "gw_server_name", "gwcfg_keep", "gwcfg_wait", "gwcfg_pending", "cfg_token_note",
    "gw_keep_base", "gw_keep_synced", "gw_keep_acked", "gw_keep_ask", "gw_keep_answered", "gw_keep_traffic",
    "gw_keep_fw_pending", "gw_keep_msg", "agent_first_start_at", "gwlink_installed_sent",
    "gwst_hi_<s>", "gwst_lo_<s>", "gwst_armed_<s>", "gwst_hi_<r>", "gwst_lo_<r>", "gwst_armed_<r>",
    "gw_status", "gw_first_panel_sent",
)


class Form(NamedTuple):
    """Форма имени: у каких ролей бывает и не след ли прежнего выпуска."""
    name: str
    roles: frozenset[Role]
    legacy: bool


class Named(NamedTuple):
    """Разобранное имя ключа: форма и значения её параметров."""
    form: Form
    params: dict[str, str]


def _forms() -> dict[str, Form]:
    own: tuple[tuple[Iterable[str], frozenset[Role]], ...] = (
        (_BOTH, frozenset({"server", "gateway"})), (_SERVER, frozenset({"server"})), (_GATEWAY, frozenset({"gateway"})))
    out = {name: Form(name, roles, False) for names, roles in own for name in names}
    return out | {name: Form(name, roles, True) for name, roles in LEGACY.items()}


FORMS: Final[Mapping[str, Form]] = _forms()


def _pattern(name: str) -> re.Pattern[str]:
    """Образец формы: вне скобок — дословно, параметр — именованная группа."""
    bits = re.split(r"<(\w+)>", name)
    return re.compile("".join(f"(?P<{b}>{PARAMS[b]})" if i % 2 else re.escape(b) for i, b in enumerate(bits)))


_PATTERNS: Final = tuple((form, _pattern(name)) for name, form in FORMS.items() if "<" in name)


def parse(key: str) -> Named | None:
    """Форма имени ключа; `None` — имя незнакомо. Две подошедшие формы — ошибка описи, а не данных."""
    found = [Named(FORMS[key], {})] if key in FORMS and "<" not in key else []
    found += [Named(form, m.groupdict()) for form, pattern in _PATTERNS if (m := pattern.fullmatch(key))]
    if len(found) > 1:
        raise RuntimeError(f"ключ подходит под несколько форм: {', '.join(n.form.name for n in found)}")
    return found[0] if found else None
