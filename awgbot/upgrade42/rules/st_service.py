"""st_service.py — ключи сервера: база, почта, обновления, копии, здоровье хоста, служба AWG, резолвер, вход, трафик."""
from __future__ import annotations

import json
from typing import Final

from awgbot.common.version import parse

from .keys import Around, Put, Rule, count, flag, iso, month, obj, pair, same, text

_WHY: Final = frozenset({"rekey", "assign", "replace", "remove", "chport", "host", "keep"})
_GONE: Final = frozenset({"reserve", "token"})             # пары серверов и бота у шлюза больше нет


def _line(value: str) -> bool:
    return len(value) == 16 and set(value) <= set("0123456789abcdef")


def _event_due(value: str, _around: Around) -> str | None:
    """Отметка «нужна копия»: причин про пару и бота шлюза у 5.0.0 нет, незнакомая — отказ, а не тихая потеря."""
    got = obj(value)
    iso(str(got.get("at")))
    why = got.get("why")
    if not isinstance(why, list) or not all(isinstance(w, dict) and w.get("kind") in _WHY | _GONE for w in why):
        raise ValueError
    kept = [w for w in why if isinstance(w, dict) and w["kind"] not in _GONE]
    return json.dumps({"at": got["at"], "why": kept}, ensure_ascii=False) if kept else None


def _ready(value: str, around: Around) -> str | None:
    """«Переезд готов» — о заданном окне; окна нет — говорить не о чем."""
    if value != "1":
        raise ValueError
    return value if around.window else None


def _bootstrap(value: str, _around: Around) -> str:
    """4.2.0 хранила «выдано», 5.0.0 — номер устройства; «0» у неё и значит «выдано, номер не известен»."""
    if value != "1":
        raise ValueError
    return "0"


def _dns(value: str) -> bool:
    return value in ("pending", "dismissed")


def _alerted(value: str, _around: Around) -> str:
    """У 5.0.0 тревога названа видом; 4.2.0 говорила только о молчащем резолвере."""
    if not flag(value):
        raise ValueError
    return "no_answer" if value == "1" else value


RULES: Final[dict[str, Rule]] = {
    "db_line": Rule("st_kernel", same(_line), soft=True),
    "email_login": Rule("st_mail", same(text)),
    "email_password": Rule("st_mail", same(text)),
    "updates_muted": Rule("st_updates", same(flag)),
    "update_notified_tag": Rule("st_updates", same(parse), soft=True),
    "backup_passphrase": Rule("st_backups", same(text)),
    "last_backup": Rule("st_backups", same(month), soft=True),
    "backup_nokey_noticed": Rule("st_backups", same(month), soft=True),
    "backup_event_due": Rule("st_backups", _event_due),
    "migration_ready_announced": Rule("st_migration", _ready),
    "admin_bootstrap_device": Rule("st_devices", _bootstrap),
    "host_boot_id": Rule("st_health", same(text)),
    "res_hi_<r>": Rule("st_health", same(count)),
    "res_lo_<r>": Rule("st_health", same(count)),
    "res_alert_<r>": Rule("st_health", same(flag)),
    "last_server_ok": Rule("st_peers", same(flag)),
    "service_down_since": Rule("st_peers", same(iso)),
    "service_alert_sent": Rule("st_peers", same(flag)),
    "private_dns_decision": Rule("st_resolver", same(_dns)),
    "resolver_alerted": Rule("st_resolver", _alerted),
    "resolver_failed_once": Rule("st_resolver", same(flag)),
    "admin_dns_alert": Rule("st_resolver", same(flag)),
    "admin_dns_failed_once": Rule("st_resolver", same(flag)),
    "ssh_open_unresolved_seen": Rule("st_firewall", same(text)),
    "ssh_port_drift_seen": Rule("st_sshaccess", same(count)),
    "rf_acct_gen": Rule("st_traffic", same(text)),
    "rf_month_rx": Rule("st_traffic", same(count)),
    "rf_month_tx": Rule("st_traffic", same(count)),
    "rf_total_sample": Rule("st_traffic", same(pair(count, " ", count))),
    "online_polled_at": Rule("st_traffic", same(count)),
    "last_monthly_reset": Rule("st_traffic", same(month)),
}
# знакомо, но 5.0.0 не нужно: следы экранов бота, незаконченные или чужие ей ходы, кэши и тексты прежнего кода
LEFT: Final = frozenset({
    "nav_history:<chat>", "list_snap:<snap>", "list_snap:m:<chat>:<mid>", "update_report_msgs", "restart_wait",
    "migration_state", "update_pending", "update_available_tag", "update_meta", "update_releases",
    "update_installed_digest", "update_installed_digest_prev", "fleet_target", "gwupd_<N>", "fleet_release",
    "email_check", "bot_identity", "backup_event_file", "restore_wait", "backup_key", "awg_promoted_iface",
    "awg_restart_needed", "rf_acct_error", "online_count", "host_metrics", "server_ok_view", "service_started_at",
    "legacy_ssh_gate_removed",
    "rsv_invite", "rsv_peer_state", "rsv_out", "rsv_in", "rsv_poll", "rsv_keys", "rsv_view", "rsv_pkg_due",
    "rsv_pkg_sent", "rsv_pkg_in", "rsv_peer_admin", "rsv_guest_links", "rsv_gw_links", "rsv_traffic", "rsv_dns",
    "rsv_record_watch", "rsv_follow", "rsv_jrn_out", "rsv_jrn_in", "rsv_tail", "rsv_tail_done", "rsv_c9", "rsv_quorum",
    "rsv_probes", "rsv_qkeys", "rsv_qlog", "rsv_rfpeer", "rsv_merged_gen", "rsv_tail_keys", "move_notified",
})


def made(around: Around) -> list[Put]:
    """Расписание «никогда» и «заглушить» 4.2.0 у 5.0.0 — один выключатель: ложится поверх прежнего ключа. Бот — включён и с
    номером из токена: сам он назовётся, когда ответит Telegram, а до тех пор 5.0.0 сочла бы его не настроенным и больше
    не спрашивала."""
    bot = json.dumps({"on": True, "number": int(around.bot), "handle": "", "name": ""})
    return [Put("st_channel_telegram", "bot_identity", bot), *([Put("st_updates", "updates_muted", "1")] if around.quiet else [])]
