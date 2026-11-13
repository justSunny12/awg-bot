"""Сторож реестра владения: таблицы базы и ключи состояния (proto/owners.toml).

Что проверяется:
- у каждой таблицы схемы есть запись `db` с владельцем, классом журнала и
  правилами копии и реплики (у таблицы состояния — запись `state`: класс, копия
  и реплика у неё по ключам); записи без таблицы нет;
- перечни, которые раньше были литералами (классы журнала, ключи-решения, ключи
  реплики и запрет начал, списки слияния копий и возврата с резерва), выводятся
  из реестра и РАВНЫ прежним литералам — эталоны ниже сняты в момент перевода;
- каждый ключ состояния находит запись `state` или стоит в снятых: формы
  с живых хостов, ключи наборов `db420`, слотовые ключи, ключи резерва, каждый
  ключ, который разбор видит в коде; место, где ключ приходит параметром, —
  в перечне UNSEEN с формами, которые оно трогает;
- запись, которой нет ни в коде, ни в съёмках, — провал: реестр не копит мёртвое;
  снятый ключ никто не пишет.

Цена ошибки: ключ без владельца при раскладке состояния по таблицам — отказ
старта на хосте; ключ, молча ставший «решением» (или переставший им быть), —
запрет записи у следующего в паре появляется там, где хост пишет своё, или
пропадает там, где решает только держатель; ключ, лишний в реплике, — данные
хоста основы у гостя.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from awgbot.domain.backup.merge import data as merge_data
from awgbot.domain.backup.merge import policy
from awgbot.domain.services.gateway_link import slotkeys
from awgbot.domain.services.reserve import state as reserve_state
from awgbot.proto import owners
from awgbot.util import dbnames
from awgbot.util.rsvjrn import classes
from awgbot.util.rsvpkg import bot as pkgbot
from tests import statekeys
from tests.archkit import ROOT

pytestmark = pytest.mark.unit

FIXTURES = ROOT / "tests" / "fixtures"

# ── эталоны: литералы кода на момент перевода на реестр ──────────────────────
# Правка реестра, меняющая любой из них, — решение о поведении журнала, реплики
# или слияния: эталон правится тем же коммитом и с тестами этого поведения.

WAS_JRN_TABLES = {
    "clients": {"block_reason": "маска", "*": "решение"},
    "client_subscription": "решение",
    "client_quota": "решение",
    "client_grace": "решение",
    "client_pause": "решение",
    "devices": {"block_reason": "маска", "private_key": "секрет", "*": "решение"},
    "device_traffic": {"traffic_limit": "решение", "missing_count": "местное", "*": "счётчик"},
    "client_routing_domains": "решение",
    "migration_cohort": "решение",
    "traffic_samples": "местное",
    "rf_samples": "местное",
    "ui_state": "местное",
    "gateways": "хост",
    "reserve_peer": "местное",
    "reserve_traffic_monthly": "местное",
    "jrn_meta": "местное",
    "jrn_events": "местное",
    "jrn_tail": "местное",
    "jrn_counts": "местное",
    "jrn_seen": "местное",
    "jrn_moments": "местное",
    "client_pause_histories": "история", "client_grace_histories": "история",
    "client_subscription_histories": "история", "client_quota_histories": "история",
    "device_friend_histories": "история", "client_block_histories": "история",
    "clients_histories": "история", "devices_histories": "история", "device_quota_histories": "история",
    "traffic_monthly": "история", "server_traffic_monthly": "история",
    # службы ядра и идентичность: пришли со схемой владельцев
    "action_log": "местное", "kernel_idem": "местное", "ev_outbox": "местное",
    # роли и коды — решения: роль администратора второго сервера и приглашение, выпущенное или
    # принятое на гостевом экземпляре, обязаны доехать журналом; ключи API — только своего хоста
    "participants": "решение", "participant_roles": "решение", "identities": "решение",
    "api_keys": "местное", "claims": "решение",
}
# таблицы состояния владельцев — на месте прежней общей: класс таблицы тот же, решения — по ключам
STATE_TABLES = ("st_slots", "st_gw", "st_identity", "st_channel_telegram", "st_backups", "st_updates", "st_kernel", "st_health",
                "st_mail", "st_resolver", "st_routing", "st_reserve", "st_migration", "st_traffic", "st_users",
                "st_sshaccess", "st_firewall", "st_ui")
WAS_JRN_TABLES.update({name: "местное" for name in STATE_TABLES})
WAS_GUEST_STATE = (
    "email_check", "email_login", "email_password",
    "private_dns_decision",
    "routing_active_gateway", "routing_manual_hold",
    "move_notified",
    "migration_state", "migration_ready_announced",
)
WAS_HOST_KEYS = ("routing_active_gateway", "routing_manual_hold", "email_check")
WAS_STATE_DECISION = tuple(k for k in WAS_GUEST_STATE if k not in WAS_HOST_KEYS)
WAS_FORBIDDEN_STATE = ("backup_", "gw_", "gwcfg_", "gwlink_", "gwupd", "update_", "updates_",
                       "fleet_", "rsv_", "restore_", "host_boot_id", "admin_bootstrap_device",
                       "admin_env_mirrored")             # отметка сведения окружения с идентичностью — этого хоста
WAS_STATE_FROM_COPY = ("gwlink_own_lists", "email_login", "email_password", "private_dns_decision")
WAS_STATE_RESET = ("email_check",)
WAS_STATE_ALWAYS_CURRENT = ("gw_removed", "admin_code_misses", "bot_identity", "restore_wait", "backup_event_due", "updates_muted",
                            "fleet_target", "fleet_release",
                            "host_boot_id", "service_started_at", "routing_host_boot_id",
                            "fw_trial", "fw_trial_last",   # проба входа: ключи новые, копия их не возит
                            "routing_host_boot_at")
WAS_STATE_ALWAYS_CURRENT_PREFIX = ("update_", "gw_join_")
WAS_PHRASE_KEYS = ("backup_passphrase", "backup_key")
WAS_TABLE_CUR = ("traffic_samples", "rf_samples", "gateways", "reserve_peer", "reserve_traffic_monthly",
                 "jrn_meta", "jrn_events", "jrn_tail", "jrn_counts", "jrn_seen", "jrn_moments",
                 "action_log", "kernel_idem", "ev_outbox", "api_keys")   # идентичность, кроме ключей API, сливается по строкам
WAS_TABLE_REP = ("ui_state",)
WAS_TABLE_APPEND = (
    "client_pause_histories", "client_grace_histories", "client_subscription_histories", "client_quota_histories",
    "device_friend_histories", "client_block_histories", "clients_histories", "devices_histories",
    "device_quota_histories", "traffic_monthly", "server_traffic_monthly",
)
WAS_TABLE_STATE = STATE_TABLES

DERIVED = {
    "rsvjrn.classes.TABLES": (lambda: classes.TABLES, WAS_JRN_TABLES),
    "rsvjrn.classes.STATE_DECISION": (lambda: classes.STATE_DECISION, WAS_STATE_DECISION),
    "rsvpkg.bot.GUEST_STATE": (lambda: pkgbot.GUEST_STATE, WAS_GUEST_STATE),
    "rsvpkg.bot.FORBIDDEN_STATE": (lambda: pkgbot.FORBIDDEN_STATE, WAS_FORBIDDEN_STATE),
    "merge.data.STATE_FROM_COPY": (lambda: merge_data.STATE_FROM_COPY, WAS_STATE_FROM_COPY),
    "merge.data.STATE_RESET": (lambda: merge_data.STATE_RESET, WAS_STATE_RESET),
    "merge.data.STATE_ALWAYS_CURRENT": (lambda: merge_data.STATE_ALWAYS_CURRENT, WAS_STATE_ALWAYS_CURRENT),
    "merge.data.STATE_ALWAYS_CURRENT_PREFIX": (lambda: merge_data.STATE_ALWAYS_CURRENT_PREFIX,
                                               WAS_STATE_ALWAYS_CURRENT_PREFIX),
    "merge.data.PHRASE_KEYS": (lambda: merge_data.PHRASE_KEYS, WAS_PHRASE_KEYS),
    "merge.policy.TABLE_CUR": (lambda: policy.TABLE_CUR, WAS_TABLE_CUR),
    "merge.policy.TABLE_REP": (lambda: policy.TABLE_REP, WAS_TABLE_REP),
    "merge.policy.TABLE_APPEND": (lambda: policy.TABLE_APPEND, WAS_TABLE_APPEND),
    "merge.policy.TABLE_STATE": (lambda: policy.TABLE_STATE, WAS_TABLE_STATE),
}

# Места, где ключ приходит параметром и разбор его не видит: «файл::функция» → формы реестра,
# которые через это место читаются и пишутся. Новое такое место без строки здесь — провал.
UNSEEN = {
    "awgbot/infra/db/core.py::get_state_json": (),                       # само хранилище: ключ — вызывающего
    "awgbot/domain/alerts.py::_mark": ("gwst_armed_*",),
    # хранилище модуля канала слотов над заглушкой базы объекта без агента: ключ — модуля
    "awgbot/domain/services/agentports_slots_chan.py::get": (),
    "awgbot/domain/services/agentports_slots_chan.py::put": (),
    "awgbot/domain/services/agentports_slots_chan.py::json": (),
    "awgbot/domain/alerts.py::streak_alert": ("gwst_hi_*", "gwst_lo_*", "gwst_armed_*"),
    # хранилище модулей слотов агента: ключ — параметром тела
    "awgbot/agent/slots/cfg/_chport.py::forget": (),                     # ключи реестра слотов — сверены отдельно
    "awgbot/agent/slots/snapshot/_snapshot.py::forget": (),
    "awgbot/agent/slots/cfg/_desired.py::error_set": ("gwcfg_link_err_N", "gwcfg_env_err_N"),
    "awgbot/agent/slots/chan/_acks.py::ack_get": ("gwlink_lists_N", "gwlink_peer_svc_N", "gwlink_own_ack_N"),
    "awgbot/agent/slots/chan/_acks.py::ack_put": ("gwlink_lists_N", "gwlink_peer_svc_N", "gwlink_own_ack_N"),
    "awgbot/agent/slots/chan/ops.py::mark": ("admin_dns_alert",),
    "awgbot/agent/slots/join/ops.py::get": ("gw_join_N",),               # хранилище сопряжения: аргумент — номер слота
    "awgbot/agent/slots/join/ops.py::save": ("gw_join_N",),
    "awgbot/agent/slots/link/_ping.py::cached": ("routing_gw_ping_N",),
    "awgbot/agent/slots/mark/_remove.py::slot_forget": ("routing_manual_hold",),
    "awgbot/domain/backup/meta.py::_state": ("gwlink_session_N", "gwlink_snap_N", "gwkeep_N", "gwlink_seen_N",
                                             "update_installed_digest", "db_line"),
    "awgbot/domain/gateway/cfg/decide.py::_cfg_json": ("gwcfg_keep", "gwcfg_wait", "gwcfg_pending"),
    "awgbot/domain/gateway/cfg/decide.py::_cfg_json_set": ("gwcfg_keep", "gwcfg_wait", "gwcfg_pending"),
    "awgbot/agent/gw/own/_nudge.py::defer_for_reassert": ("gw_own_defer", "gw_peer_svc_pending"),
    "awgbot/agent/gw/own/_nudge.py::nudge_due": ("gw_own_nudge", "gw_peer_svc_nudge"),
    "awgbot/agent/gw/own/_nudge.py::nudge_note": ("gw_own_nudge", "gw_peer_svc_nudge"),
    "awgbot/agent/gw/own/_nudge.py::nudge_on_fact": ("gw_own_nudge",),
    "awgbot/domain/services/gateway_link/slotkeys.py::forget": (),       # ключи реестра слотов — сверены отдельно
    "awgbot/agent/reserve/rfpeer/slot.py::_rf_slot_gone": ("routing_gw_N_announced",),
    "awgbot/agent/reserve/pair/state.py::rsv_get": (),           # reserve.state.KEYS — сверены отдельно
    "awgbot/agent/reserve/pair/state.py::rsv_put": (),
    # удаление пары: ключи — всё состояние резерва из этого же реестра (unpair_keys), сверены сторожем снятия пары
    "awgbot/agent/reserve/pair/state.py::rsv_clear_all": (),
    "awgbot/agent/routing/_announce.py::_rt_announce": ("routing_gw_N_announced", "routing_link_announced"),
    "awgbot/agent/routing/_tick.py::_rt_decide": ("routing_gw_N_up_streak", "routing_gw_N_announced",
                                                  "routing_link_up_streak", "routing_link_announced"),
    "tools/rsvbusy.py::st": ("rsv_out", "rsv_in"),
}


@pytest.fixture(scope="module")
def reg():
    owners.load.cache_clear()
    return owners.load()


@pytest.fixture(scope="module")
def scan():
    return statekeys.Scan()


@pytest.fixture(scope="module")
def uses(scan):
    return list(scan.uses())


def _manifest_keys() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for path in sorted((FIXTURES / "db420").glob("*/manifest.json")):
        for key in json.loads(path.read_text(encoding="utf-8"))["server_state"]["keys"]:
            out.setdefault(key, []).append(path.parent.name)
    return out


# ── таблицы базы ────────────────────────────────────────────────────────────

def _schema_tables(tmp: Path) -> set[str]:
    from awgbot.infra.db import Database
    db = Database(str(tmp / "owners.db"))
    try:
        db.init_schema()
        rows = db._connection().execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall()
    finally:
        db.close()
    return {r[0] for r in rows}


def test_every_table_of_the_schema_has_an_owner_and_no_record_is_left_without_a_table(reg, tmp_path):
    tables = _schema_tables(tmp_path)
    state_tables = {r.name for r in reg.of_kind("state")}
    recorded = {r.name for r in reg.of_kind("db")}
    assert not recorded & state_tables, f"таблица записана и как db, и как state: {sorted(recorded & state_tables)}"
    assert state_tables == set(STATE_TABLES)
    recorded |= state_tables
    assert tables - recorded == set(), f"таблицы без записи [db.*] или [state.*] в owners.toml: {sorted(tables - recorded)}"
    assert recorded - tables == set(), f"записи [db.*] и [state.*] без таблицы в схеме: {sorted(recorded - tables)}"


def test_every_table_record_says_journal_class_backup_and_replica(reg):
    bad = []
    for rec in reg.of_kind("db"):
        replica = rec.data.get("replica")
        if "jrn" not in rec.data or rec.data.get("backup") not in ("in", "out") or not isinstance(replica, dict) \
                or replica.get("pkg") not in ("in", "out") \
                or replica.get("merge") not in ("rows", "cur", "rep", "append") or set(replica) != {"pkg", "merge"}:
            bad.append(rec.name)
    assert not bad, f"записи таблиц без jrn, backup или replica {{pkg, merge}}: {bad}"
    # вне копии — только то, что о живом процессе (журнал данных, исходы действий, очередь событий); такая таблица
    # не едет и в реплику
    assert reg.tables("backup", "out") == ("jrn_meta", "jrn_events", "jrn_tail", "jrn_counts", "jrn_seen", "jrn_moments",
                                           "kernel_idem", "ev_outbox")
    assert set(reg.tables("backup", "out")) <= set(reg.tables("replica", "out", "pkg"))


def test_tables_merged_by_columns_are_exactly_those_with_column_rules(reg):
    assert set(reg.tables("replica", "rows", "merge")) == set(policy.TABLES), \
        "replica.merge = \"rows\" и правила колонок policy.TABLES разошлись"
    assert policy.all_tables() == {r.name for r in (*reg.of_kind("db"), *reg.of_kind("state"))}


def test_history_tables_are_those_of_the_history_class(reg):
    assert list(reg.tables("jrn", "история")) == dbnames.HISTORY_TABLES


def test_tables_out_of_the_replica_are_those_the_package_empties(reg):
    """`pkg = "out"` — ровно то, что сборка реплики стирает: истории и названные в `_strip`."""
    src = (ROOT / "awgbot" / "agent" / "reserve" / "package" / "bot.py").read_text(encoding="utf-8")
    emptied = set(re.findall(r'"DELETE FROM ([a-z_]+)"', src)) | set(dbnames.HISTORY_TABLES)
    assert set(reg.tables("replica", "out", "pkg")) == emptied
    # состояние в реплике — по ключам: таблицы состояния записаны видом state, а не db
    assert "keep_only(con, GUEST_STATE)" in src
    assert not [r.name for r in reg.of_kind("db") if r.name.startswith("st_")]


# ── до и после: перечни из реестра равны прежним литералам ───────────────────

@pytest.mark.parametrize("name", sorted(DERIVED))
def test_the_list_derived_from_the_registry_equals_the_former_literal(name):
    got, was = DERIVED[name]
    value = got()
    assert value == was, f"{name}: из реестра вышло не то, что было литералом"
    assert type(value) is type(was), f"{name}: тип перечня сменился ({type(value).__name__})"


def test_decision_keys_are_exact_keys_that_go_to_the_replica(reg):
    """Решение, которое не едет в реплику, гостю неизвестно; маска в условии SQL — не ключ."""
    for form in (*classes.STATE_DECISION, *pkgbot.GUEST_STATE, *merge_data.STATE_FROM_COPY, *merge_data.STATE_RESET,
                 *merge_data.STATE_ALWAYS_CURRENT, *merge_data.PHRASE_KEYS):
        assert reg.find_state(form).exact, form
    assert set(classes.STATE_DECISION) <= set(pkgbot.GUEST_STATE)


def test_no_replica_key_starts_with_a_forbidden_prefix():
    assert [k for k in pkgbot.GUEST_STATE if k.startswith(pkgbot.FORBIDDEN_STATE)] == []


# ── ключи состояния: каждый находит запись ──────────────────────────────────

def test_every_key_form_of_the_live_hosts_is_recorded(reg):
    missing = [k for k in statekeys.live_forms(FIXTURES / "live_state_keys.txt") if reg.find_state(k) is None]
    assert not missing, f"формы с живых хостов без записи state и не в снятых: {missing}"


def test_every_key_of_the_db420_sets_is_recorded(reg):
    missing = {k: sets for k, sets in _manifest_keys().items() if reg.find_state(k) is None}
    assert not missing, f"ключи наборов db420 без записи state: {missing}"


def test_every_slot_key_is_recorded_as_a_slot_form(reg):
    for name in slotkeys.KEYS:
        rec = reg.find_state(slotkeys.key(name, 3))
        assert rec is not None, f"слотовый ключ {name} без записи state"
        assert "N" in rec.form, f"{name}: запись {rec.form} — не форма с номером слота"
        assert rec.retired or rec.table in ("st_slots", "st_updates"), f"{name}: слотовый ключ записан в {rec.table}"


def test_every_reserve_key_is_recorded_in_the_reserve_table(reg):
    for key in reserve_state.KEYS:
        rec = reg.find_state(key)
        assert rec is not None and rec.table == "st_reserve" and not rec.retired, key


def test_every_key_the_code_names_is_recorded(reg, uses, scan):
    missing = sorted({f"{k}  ({u.where}:{u.line})" for u in uses for k in u.keys if reg.find_state(k) is None})
    missing += sorted(k for k in scan.sql_keys() if reg.find_state(k) is None)
    assert not missing, "ключи состояния в коде без записи state в owners.toml:\n" + "\n".join(missing)


def test_places_where_the_key_comes_as_a_parameter_are_listed(reg, uses):
    places = {u.where for u in uses if not u.keys}
    assert places - set(UNSEEN) == set(), (
        "ключ состояния приходит параметром — разбор его не видит; впиши место в UNSEEN с формами ключей:\n"
        + "\n".join(sorted(f"{u.where}:{u.line}  {u.expr}" for u in uses if not u.keys and u.where not in UNSEEN)))
    assert set(UNSEEN) - places == set(), f"в UNSEEN места, которых в коде уже нет: {sorted(set(UNSEEN) - places)}"
    forms = set(reg.state_forms(retired=False))
    bad = {place: [f for f in listed if f not in forms] for place, listed in UNSEEN.items()}
    assert not any(bad.values()), f"в UNSEEN формы, которых нет в реестре: { {p: f for p, f in bad.items() if f} }"


def test_the_scan_sees_keys_and_blind_spots():
    """Сторож сторожа: разбор находит ключ в литерале, константе, f-строке и помощнике слота,
    а ключ-параметр называет невидимым — иначе проверки выше проходят на пустом месте."""
    s = statekeys.Scan()
    seen = {k for u in s.uses() for k in u.keys}
    for key in ("legacy_ssh_gate_removed", "migration_state", "routing_gw_1_up_streak", "gwlink_seen_1",
                "rt_src_bad2:x", "routing_switched_at", "last_backup"):
        assert key in seen, f"разбор не увидел {key}"
    assert any(not u.keys for u in s.uses())
    assert "rsv_tail_keys" in s.sql_keys()


# ── реестр не копит мёртвое ─────────────────────────────────────────────────

def _in_code(reg, uses, scan) -> set[str]:
    """Формы, которым в коде соответствует хоть что-то: вызов, SQL, реестры ключей, перечень UNSEEN, литерал."""
    keys = {k for u in uses for k in u.keys} | scan.sql_keys() | set(reserve_state.KEYS)
    keys |= {slotkeys.key(name, 3) for name in slotkeys.KEYS}
    forms = {rec.form for rec in map(reg.find_state, keys) if rec is not None}
    forms |= {f for listed in UNSEEN.values() for f in listed}
    literals = {v for consts in scan.local.values() for values in consts.values() for v in values}
    forms |= {f for f in reg.state_forms() if f in literals or f.rstrip("*") in literals}
    return forms


def _in_fixtures(reg) -> set[str]:
    keys = set(statekeys.live_forms(FIXTURES / "live_state_keys.txt")) | set(_manifest_keys())
    return {rec.form for rec in map(reg.find_state, keys) if rec is not None}


def test_no_record_without_a_key_in_code_or_fixtures(reg, uses, scan):
    dead = sorted(set(reg.state_forms(retired=False)) - _in_code(reg, uses, scan) - _in_fixtures(reg))
    assert not dead, f"записи state, которым не соответствует ни один ключ ни в коде, ни в съёмках: {dead}"


def test_a_retired_key_is_known_from_old_bases_and_nobody_writes_it(reg, uses, scan):
    retired = set(reg.state_forms(retired=True))
    known = _in_fixtures(reg) | {rec.form for rec in (reg.find_state(slotkeys.key(n, 3)) for n in slotkeys.KEYS)
                                 if rec is not None}
    assert retired - known == set(), f"снятые ключи, которых нет ни в съёмках, ни в реестре слотов: {sorted(retired - known)}"
    written = sorted({f"{k} ({u.where}:{u.line})" for u in uses if u.write for k in u.keys
                      if reg.find_state(k) is not None and reg.find_state(k).retired})
    assert not written, f"снятый ключ пишется — у него есть владелец, место ему в записи state: {written}"


def test_a_retired_key_kept_current_by_restore_is_only_the_one_still_read(reg):
    """Снятый ключ с правилом копии — долг: уйдёт вместе с последним чтением в коде."""
    kept = [k.form for k in reg.state if k.retired and k.backup != "line"]
    assert kept == ["routing_host_boot_at"], kept
