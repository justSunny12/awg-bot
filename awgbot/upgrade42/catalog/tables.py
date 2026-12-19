"""tables.py — таблицы базы 4.2.0 и их колонки; схема одна у обеих ролей.

Сверяется с базой, которую создал код тега, и со схемами живых хостов (tests5/upgrade42/test_tables.py). Порядок колонок —
тега; у живых баз он свой, поэтому читают всегда по именам.
"""
from __future__ import annotations

from typing import Final

COLUMNS: Final[dict[str, tuple[str, ...]]] = {
    "clients": ("id", "tg_id", "name", "device_limit", "block_reason", "activation_status", "invite_code",
        "is_service", "created_at", "kind", "tg_name", "tg_name_at", "tg_username", "routing_allowed"),
    "client_subscription": ("client_id", "period_start", "period_end", "period_kind", "status",
        "notified_thresholds"),
    "client_quota": ("client_id", "traffic_limit", "bonus_bytes", "bonus_granted_month",
        "traffic_notified"),
    "client_grace": ("client_id", "grace_used", "grace_pending_cut"),
    "client_pause": ("client_id", "pause_active_since", "pause_reserved_days", "pause_used_days",
        "pause_balance_days", "pause_mode", "pause_saved_end", "resume_code"),
    "devices": ("id", "client_id", "name", "private_key", "public_key", "preshared_key", "address",
        "block_reason", "routing_on", "iface", "is_gateway", "twin_of", "created_at", "holder_client_id"),
    "device_traffic": ("device_id", "traffic_limit", "traffic_rx_month", "traffic_tx_month",
        "traffic_rx_period", "traffic_tx_period", "rf_rx_month", "rf_tx_month", "last_handshake",
        "missing_count"),
    "device_friend": ("device_id", "friend_tg_id", "friend_code", "friend_status"),
    "client_routing_domains": ("client_id", "domain", "added_at"),
    "migration_cohort": ("device_id",),
    "traffic_samples": ("device_id", "last_rx", "last_tx", "last_update"),
    "rf_samples": ("device_id", "last_up", "last_dn", "last_update"),
    "server_traffic_monthly": ("id", "month", "rf_rx", "rf_tx", "archived_at"),
    "server_state": ("key", "value"),
    "ui_state": ("chat_id", "nav_message_id", "content_msg_ids"),
    "gateways": ("id", "device_id", "link_if", "link_port", "link_cidr", "preferred", "lan_subnets",
        "label", "lan_mode", "created_at"),
    "reserve_peer": ("id", "name", "host", "pair_if", "pair_port", "peer_port", "pair_cidr", "listener",
        "bot_username", "peer_admin_id", "created_at"),
    "reserve_traffic_monthly": ("id", "month", "dir", "rx", "tx", "archived_at"),
    "jrn_meta": ("id", "epoch", "holder", "role", "capture", "applying", "applied", "acked", "snap_i",
        "fork_i", "cnt_bn", "cnt_ack", "cnt_s0", "cnt_s1", "changed_at", "why"),
    "jrn_events": ("i", "e", "t", "op", "k", "c", "o", "at"),
    "jrn_tail": ("i", "e", "t", "op", "k", "c", "o", "at", "state"),
    "jrn_counts": ("s", "month", "device_id", "rx", "tx", "rf_rx", "rf_tx", "hs"),
    "jrn_seen": ("host", "s"),
    "client_pause_histories": ("id", "client_id", "pause_active_since", "pause_reserved_days",
        "pause_used_days", "pause_balance_days", "pause_mode", "pause_saved_end", "archived_at",
        "close_reason"),
    "client_grace_histories": ("id", "client_id", "grace_used", "grace_pending_cut", "archived_at",
        "close_reason"),
    "client_subscription_histories": ("id", "client_id", "period_start", "period_end", "period_kind",
        "status", "archived_at", "close_reason"),
    "client_quota_histories": ("id", "client_id", "traffic_limit", "bonus_bytes", "bonus_granted_month",
        "archived_at", "close_reason"),
    "device_friend_histories": ("id", "device_id", "client_id", "friend_tg_id", "friend_code",
        "friend_status", "archived_at", "close_reason"),
    "client_block_histories": ("id", "client_id", "block_reason", "archived_at", "close_reason"),
    "clients_histories": ("id", "client_id", "tg_id", "name", "device_limit", "block_reason", "is_service",
        "created_at", "archived_at", "close_reason"),
    "devices_histories": ("id", "device_id", "client_id", "name", "public_key", "address", "block_reason",
        "traffic_limit", "created_at", "archived_at", "close_reason"),
    "device_quota_histories": ("id", "device_id", "client_id", "traffic_limit", "archived_at",
        "close_reason"),
    "traffic_monthly": ("id", "device_id", "client_id", "month", "rx", "tx", "rf_rx", "rf_tx",
        "archived_at"),
}

# Таблицы, которые 4.2.0 заводит и на шлюзе, но данных в них там не держит: своих у шлюза — состояние, меню и строка
# эпохи журнала.
PEOPLE: Final[frozenset[str]] = frozenset(COLUMNS) - {"server_state", "ui_state", "jrn_meta"}
# Что сама 4.2.0 кладёт в них на старте любой роли: служебный профиль, его подписка и квота — по строке.
SERVICE_OWNED: Final[frozenset[str]] = frozenset({"client_subscription", "client_quota"})
