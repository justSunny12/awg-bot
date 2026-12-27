"""state.py — V-20, V-21, V-22, V-25, V-27: ключи состояния. Сверяется весь перечень `st_*`: чего не ждали — расхождение.

Таблицы форм — по бумаге правил, отдельно от `rules`; форма, которой здесь нет, в 5.0.0 попасть не должна.
"""
from __future__ import annotations

import re
from typing import Final, Iterator, Mapping, NamedTuple

from awgbot.common.version import parse as version
from awgbot.proto import owners

from .. import target
from ..source import state
from . import expect as e
from .expect import About, Expect, Want, agrees
from .frame import Diff, Seen
from .net import window


class Form(NamedTuple):
    """`soft` — негодное значение вправе остаться; `point` — пункт сверки."""
    table: str
    want: Expect
    soft: bool = False
    to: str = ""
    point: int = 21


def _same(value: str, _a: About) -> Want:
    return value


def _tag(value: str, _a: About) -> Want:
    return value if version(value) is not None else None


def _line(value: str, _a: About) -> Want:
    return value if re.fullmatch("[0-9a-f]{16}", value) else None


_AS_IS: Final[Mapping[str, str]] = {                       # таблица 5.0.0 → формы, чьё значение дословно то же
    "st_mail": "email_login email_password",
    "st_updates": "updates_muted",
    "st_backups": "backup_passphrase",
    "st_traffic": "rf_acct_gen rf_month_rx rf_month_tx rf_total_sample online_polled_at last_monthly_reset",
    "st_health": "host_boot_id res_hi_<r> res_lo_<r> res_alert_<r>",
    "st_peers": "last_server_ok service_down_since service_alert_sent",
    "st_resolver": "private_dns_decision resolver_failed_once admin_dns_alert admin_dns_failed_once",
    "st_routing": "routing_switched_at routing_lists_updated_at routing_host_boot_id rt_infra_announced gwlink_lan_feeds_miss",
    "st_firewall": "ssh_open_unresolved_seen",
    "st_sshaccess": "ssh_port_drift_seen",
    "st_slots": "gw_removed gw_chport_cur gw_chport_prev gw_i1_none_told gwlink_own_lists gw_link_port_hand_<N> "
                "routing_gw_ping_<N> gwcfg_gen_<N> gwlink_svc_<N>",
}
SERVER: Final[Mapping[str, Form]] = {
    **{form: Form(table, _same, point=20) for table, forms in _AS_IS.items() for form in forms.split()},
    "db_line": Form("st_kernel", _line, point=20),
    "update_notified_tag": Form("st_updates", _tag, soft=True, point=20),
    "last_backup": Form("st_backups", e.month, soft=True, point=20),
    "backup_nokey_noticed": Form("st_backups", e.month, soft=True, point=20),
    "backup_event_due": Form("st_backups", e.copy_due),
    "migration_ready_announced": Form("st_migration", lambda v, a: v if a.window else None, point=20),
    "admin_bootstrap_device": Form("st_devices", lambda _v, _a: "0"),
    "resolver_alerted": Form("st_resolver", lambda v, _a: "no_answer" if v == "1" else v),
    "routing_active_gateway": Form("st_routing", e.slot, point=22),
    "routing_manual_hold": Form("st_routing", e.slot, point=22),
    "routing_link_ok": Form("st_routing", lambda v, a: "0" if a.slots else v),
    "rt_infra_bad": Form("st_routing", lambda _v, _a: e.Rec({"op": "", "code": "", "os": ""})),
    "gwlink_lan_feeds_at": Form("st_routing", lambda v, a: v if a.feeds else None, point=20),
    "gwlink_lan_feeds_checked": Form("st_slots", lambda v, a: e.epoch(v, a) if a.feeds else None, soft=True),
    "gwlink_own_upto_<N>": Form("st_slots", lambda v, _a: None if v == " 0" else v, point=20),
    "gwlink_i1_<N>": Form("st_slots", e.first_line, point=20),
    "gwlink_snap_<N>": Form("st_slots", e.snap, soft=True),
    "gwlink_snap_at_<N>": Form("st_slots", e.moment, soft=True, point=20),
    "gwlink_snap_ts_<N>": Form("st_slots", e.moment, soft=True, point=20),
    "gwlink_seen_<N>": Form("st_slots", e.moment, soft=True),
    "gwkeep_<N>": Form("st_slots", e.keep, soft=True),
    "gwlink_lists_<N>": Form("st_slots", e.ack, soft=True),
    "gwlink_peer_svc_<N>": Form("st_slots", e.ack, soft=True),
    "gwlink_own_ack_<N>": Form("st_slots", e.ack, soft=True),
    "gwlink_own_rej_<N>": Form("st_slots", e.rejected, soft=True),
}
GATEWAY: Final[Mapping[str, Form]] = {form: f._replace(point=27) for form, f in {
    "db_line": Form("st_kernel", _line),
    "host_boot_id": Form("st_health", _same),
    "gwst_hi_<r>": Form("st_health", _same, to="res_hi_<r>"),
    "gwst_lo_<r>": Form("st_health", _same, to="res_lo_<r>"),
    "gwst_armed_<r>": Form("st_health", _same, to="res_alert_<r>"),
    "gw_traffic": Form("st_gw_host", e.traffic, to="month"),
    "gw_keep_traffic_got": Form("st_gw_host", e.month, to="month_got"),
    "gw_bundle_issued_at": Form("st_gw_host", lambda v, a: None if v == "0" else e.epoch(v, a), to="issued_at"),
    "gw_ssh_port_seen": Form("st_gw_sshaccess", _same, to="port_seen"),
    "gw_lan_counters": Form("st_gw_lan", e.counters, soft=True, to="counters"),
    "gw_lan_lists_fails": Form("st_gw_lan", lambda v, _a: e.Rec({"n": int(v)}), soft=True, to="lists_fails"),
    "gw_own_base": Form("st_gw_own", e.canon, to="base"),
    "gw_own_pending": Form("st_gw_own", e.own_edits, to="pending"),
    "gw_own_fp": Form("st_gw_own", lambda v, _a: v if re.fullmatch("([0-9a-f]{64})?", v) else None, to="files_print"),
    "gw_own_rej": Form("st_gw_own", e.own_rejected, soft=True, to="rejected"),
    "gw_svc_local": Form("st_gw_svc", e.services, soft=True, to="local"),
    "gw_keep_synced": Form("st_gw_keep", _same, to="synced"),
    "gw_keep_fw_pending": Form("st_gw_keep", _same, to="fw_pending"),
    "gw_keep_traffic": Form("st_gw_keep", e.sent, soft=True, to="sent"),
    "agent_first_start_at": Form("st_gw_join", _same, to="first_start"),
    "gwlink_installed_sent": Form("st_gw_join", _same, to="installed_sent"),
}.items()}

Place = tuple[str, str]
_LINE: Final = ("st_kernel", "db_line")


def _wanted(s: Seen, about: About) -> tuple[dict[Place, tuple[int, str, Want]], list[Diff]]:
    """Что обязано лежать: место → (пункт, форма 4.2.0, значение)."""
    forms = SERVER if s.site.role == "server" else GATEWAY
    out: dict[Place, tuple[int, str, Want]] = {}
    bad: list[Diff] = []
    for key in state.read(s.old).keys:
        form = forms.get(key.form.name)
        if form is None or ("N" in key.params and int(key.params["N"]) not in about.slots):
            continue
        try:
            want = form.want(key.value, about)
        except e.BAD:
            if not form.soft:
                bad.append(Diff(form.point, key.form.name))
            continue
        if want is not None:
            name = re.sub(r"<(\w+)>", lambda m: key.params[m[1]], form.to) or key.name
            out[form.table, name] = (form.point, key.form.name, want)
    return out, bad


def _server(s: Seen, about: About, out: dict[Place, tuple[int, str, Want]]) -> None:
    for n in about.slots:
        out["st_slots", f"gwlink_line_{n}"] = (21, "gwlink_line_<N>", e.behind(s.at))
        if ("st_slots", f"gwlink_snap_{n}") not in out:    # моменты снимка — только вместе с ним
            for what in ("at", "ts"):
                out.pop(("st_slots", f"gwlink_snap_{what}_{n}"), None)
    bot = (s.site.env.get("BOT_TOKEN") or "0").partition(":")[0]
    out["st_channel_telegram", "bot_identity"] = (21, "bot_identity", e.Rec({"on": True, "number": int(bot), "handle": "", "name": ""}))
    if str(s.site.conf.get("updates.poll_schedule")).lower() == "never":
        out["st_updates", "updates_muted"] = (20, "updates_muted", "1")


def _gateway(s: Seen, linked: bool, out: dict[Place, tuple[int, str, Want]]) -> None:
    keys = {str(k["key"]): str(k["value"]) for k in s.was("server_state")}
    said = e.said_by_server(keys)
    if said is not None:
        out["st_gw_channel", "server"] = (27, "gwlink_role", said)
    out.update({("st_gw_mon", name): (27, "gwst_hi_<s>", rec) for name, rec in e.series(keys).items()})
    if linked:
        out["st_gw_keep", "synced"] = (27, "gw_keep_synced", "1")


def keys(s: Seen, *, linked: bool, feeds: bool) -> Iterator[Diff]:
    role = s.site.role
    about = About(frozenset(s.slots()), bool(window(s)[0]), feeds)
    want, bad = _wanted(s, about)
    yield from bad
    if role == "server":
        _server(s, about, want)
    else:
        _gateway(s, linked, want)
    lie: dict[Place, str] = {}
    for table in sorted(t for t in s.new.shape().tables if t.startswith("st_")):
        for row in s.now(table, "key", "value", "updated_at"):
            lie[table, str(row["key"])] = str(row["value"])
            if row["updated_at"] != s.at and (table, row["key"]) != _LINE:
                yield Diff(25, f"{table}.updated_at")
    # линию без годной прежней заводит схема
    if _LINE not in want and re.fullmatch("[0-9a-f]{16}", lie.get(_LINE, "")):
        lie.pop(_LINE)
    for place in sorted(want.keys() | lie.keys()):
        if place not in want:
            yield Diff(25, f"{place[0]}: лишний ключ")
        elif place not in lie or not agrees(lie[place], want[place][2]):
            yield Diff(want[place][0], want[place][1])
    yield from _owned(lie, target.owners(role))


def _owned(lie: Mapping[Place, str], mine: frozenset[str]) -> Iterator[Diff]:
    """V-25: у ключа есть запись реестра, и её владелец в этой роли есть — иначе ключа никто не прочёл бы."""
    book = owners.load()
    for table in sorted({t for t, _key in lie}):
        record = book.find("state", table)
        if record is None or record.owner not in mine or \
                any(book.find_state(key, table=table) is None for t, key in lie if t == table):
            yield Diff(25, table)
