"""Ключи состояния сервера: каждая форма 4.2.0 имеет одну судьбу, а записанное 5.0.0 читает своим же кодом.

Цена ошибки: секунды вместо момента — «не проверялось никогда» или падение такта; запасной слот пары, выбранный
активным, — доступ через шлюзы в никуда; пароль почты шлюза, осевший в новой базе; удалённая причина — копия, которую
никто не снимет.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3

import pytest

from awgbot.agent.kernel.db import Kernel
from awgbot.agent import roles
from awgbot.agent.slots.store.state import State as SlotState
from awgbot.agent.wire.gwchan import keep as wkeep
from awgbot.agent.wire.gwchan import snapshot as wsnap
from awgbot.proto import owners
from awgbot.upgrade42.catalog.state import FORMS
from awgbot.upgrade42.errors import MoveError
from awgbot.upgrade42.rules import st_routing
from awgbot.upgrade42.rules.net import Window
from awgbot.upgrade42.rules.server import LEFT, RULES
from awgbot.upgrade42.rules.st_routing import HOME_URLS

from .conftest import AT

ISO = "2026-11-05T15:31:16+03:00"
PASSWORD = "DUMMY-mail-password"
FP = "0b5ad9b43ff8"                                             # отпечаток, которому в настройках адреса нет
SNAP = {"bundle": {"admin_ips": "10.8.1.2", "lan_subnets": "192.0.2.0/24", "lan_mode": "1", "resolver": "10.9.1.1",
                   "peer_lan_nets": "", "gone": "x"}, "link_contract": "1", "mark_status": "confirmed",
        "agent_version": "4.2.0", "awg_generation": 1, "egress_ok": None, "lan_addr": "192.0.2.7", "rev": 4, "ts": ISO,
        "boot_id": "b" * 36, "peer_nets": {"ok": False, "missing": ["198.51.100.0/24"]},
        "cfg": {"gen": 3, "env": "a" * 16, "link": "", "token": "c" * 16, "bot": "d" * 16},
        "agent_bot": {"username": "gw_bot"}, "adapters": {"tg": 1}, "rsv": {"seen": "ok"}, "quo": {"w": "ok"}}
KEEP = {"v": 1, "hash": "3a6f8daa569db210", "at": ISO, "got": ISO, "agent": "4.2.0", "dev": "pub", "offer": "restore",
        "offer_from": ISO, "asked": "device", "traffic": {"month": "2026-11", "rx": 5, "tx": 6},
        "items": {"conf": {"app.monitoring.alert_streak": 5}, "mail": {"login": "a", "password": PASSWORD},
                  "fw": {"SSH_FILTER": "1", "SSH_ALLOW": "192.0.2.5  2001:db8::1 198.51.100.0/24", "OTHER": "x"}}}
ACK = {"ok": False, "hash": "ab" * 32, "n": 3, "at": ISO, "error": "не записалось"}
OWN = {"gen": "56eabcce", "ver": 2, "items": {"example.org": ["vpn", 1, ISO]}}


def j(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


# форма → (значение 4.2.0, таблица, значение 5.0.0); `...` — дословно
SAMPLES: dict[str, tuple[str, str, object]] = {
    "db_line": ("0123456789abcdef", "st_kernel", ...),
    "email_login": ("me@example.com", "st_mail", ...), "email_password": (PASSWORD, "st_mail", ...),
    "updates_muted": ("0", "st_updates", ...), "update_notified_tag": ("v4.2.0.1", "st_updates", ...),
    "backup_passphrase": (" DUMMY  phrase ", "st_backups", ...), "last_backup": ("2026-12", "st_backups", ...),
    "backup_nokey_noticed": ("2026-11", "st_backups", ...),
    "backup_event_due": (j({"at": ISO, "why": [{"kind": "reserve", "name": "второй"}, {"kind": "token", "slot": 1}, {"kind": "assign", "slot": 2,
                                                "name": "Шлюз 2", "label": "дача"}]}),
                         "st_backups", {"at": ISO, "why": [{"kind": "assign", "slot": 2, "name": "Шлюз 2", "label": "дача"}]}),
    "migration_ready_announced": ("1", "st_migration", ...), "admin_bootstrap_device": ("1", "st_devices", "0"),
    "host_boot_id": ("boot", "st_health", ...), "res_hi_<r>": ("3", "st_health", ...), "res_lo_<r>": ("0", "st_health", ...),
    "res_alert_<r>": ("1", "st_health", ...), "last_server_ok": ("1", "st_peers", ...),
    "service_down_since": (ISO, "st_peers", ...), "service_alert_sent": ("1", "st_peers", ...),
    "private_dns_decision": ("dismissed", "st_resolver", ...), "resolver_alerted": ("1", "st_resolver", "no_answer"),
    "resolver_failed_once": ("0", "st_resolver", ...), "admin_dns_alert": ("1", "st_resolver", ...),
    "admin_dns_failed_once": ("0", "st_resolver", ...), "ssh_open_unresolved_seen": ("a.example,b.example", "st_firewall", ...),
    "ssh_port_drift_seen": ("2222", "st_sshaccess", ...), "rf_acct_gen": ("boot:17", "st_traffic", ...),
    "rf_month_rx": ("101", "st_traffic", ...), "rf_month_tx": ("202", "st_traffic", ...),
    "rf_total_sample": ("7 8", "st_traffic", ...), "online_polled_at": ("1793881871", "st_traffic", ...),
    "last_monthly_reset": ("2026-11", "st_traffic", ...),
    "routing_active_gateway": ("2", "st_routing", ...), "routing_manual_hold": ("1", "st_routing", ...),
    "routing_switched_at": (ISO, "st_routing", ...), "routing_link_ok": ("1", "st_routing", "0"),
    "routing_lists_updated_at": ("1793881871", "st_routing", ...), "routing_host_boot_id": ("boot", "st_routing", ...),
    "rt_infra_bad": ("nft: старый текст", "st_routing", {"op": "", "code": "", "os": ""}),
    "rt_infra_announced": ("1", "st_routing", ...), "gwlink_lan_feeds_at": ("1793881871", "st_routing", ...),
    "gwlink_lan_feeds_miss": ("2", "st_routing", ...),
    "gw_removed": (j([{"slot": 3, "link_gw_pub": "a", "device_pub": "b", "at": ISO}]), "st_slots", ...),
    "gw_chport_cur": ("8444", "st_slots", ...), "gw_chport_prev": (f"8443|{ISO}", "st_slots", ...),
    "gw_i1_none_told": ("1", "st_slots", ...), "gwlink_own_lists": (j(OWN), "st_slots", ...),
    "gwlink_lan_feeds_checked": ("1793881876", "st_slots", ISO),
    "gw_link_port_hand_<N>": ("443", "st_slots", ...), "routing_gw_ping_<N>": (f"12 {ISO}", "st_slots", ...),
    "gwcfg_gen_<N>": ("9", "st_slots", ...),
    "gwlink_svc_<N>": (j([{"t": "_smb._tcp", "n": "nas", "h": "nas", "p": 445, "a": "192.0.2.9"}]), "st_slots", ...),
    "gwlink_own_upto_<N>": ("r1 2", "st_slots", ...),
    "gwlink_i1_<N>": (j({"want": "<b 0x01>", "next_at": ISO, "tries": 2}), "st_slots",
                      {"want": "<b 0x01>", "next_at": ISO, "tries": 2, "rid": ""}),
    "gwlink_snap_<N>": (j(SNAP), "st_slots", {
        **{k: v for k, v in SNAP.items() if k not in ("agent_bot", "adapters", "rsv", "quo")},
        "bundle": {k: v for k, v in SNAP["bundle"].items() if k != "gone"}, "cfg": {"gen": 3, "env": "a" * 16, "link": ""}}),
    "gwlink_snap_at_<N>": ("2026-11-05T15:31:16.5", "st_slots", ISO), "gwlink_snap_ts_<N>": (ISO, "st_slots", ...),
    "gwlink_seen_<N>": ("2026-11-05T12:31:16+00:00", "st_slots", ISO),
    "gwkeep_<N>": (j(KEEP), "st_slots", {
        "v": 1, "at": ISO, "got": ISO, "agent": "4.2.0", "dev": "pub", "traffic": KEEP["traffic"],
        "items": {"fw": {"SSH_FILTER": "1", "SSH_ALLOW": "192.0.2.5 198.51.100.0/24"}},
        "hash": wkeep.print_(wkeep.Items(fw={"SSH_FILTER": "1", "SSH_ALLOW": "192.0.2.5 198.51.100.0/24"}))}),
    **{name: (j(ACK), "st_slots", {"ok": False, "hash": "ab" * 32, "n": 3, "at": ISO})
       for name in ("gwlink_lists_<N>", "gwlink_peer_svc_<N>", "gwlink_own_ack_<N>")},
    "gwlink_own_rej_<N>": (j([["example.com", "не домен"], ["s.example", "хост сервера"], ["b.example", "максимум 500 доменов"],
                              ["c.example", "другая причина"]]),
                           "st_slots", [["example.com", "not_domain"], ["s.example", "server_host"], ["b.example", "limit"]]),
}
PARAM = {"N": "2", "r": "ram", "fp": FP, "chat": "-100", "mid": "7", "snap": "abcdefghij"}


def named(form: str) -> str:
    for p, v in PARAM.items():
        form = form.replace(f"<{p}>", v)
    return form


@pytest.fixture
def state(base420, edit):
    """Набор `gateways` (слоты 1 и 2) с состоянием теста вместо своего."""
    def run(keys: dict[str, str], *sql: str):
        path = base420("gateways")
        edit(path, "DELETE FROM server_state", *sql)
        con = sqlite3.connect(path)
        with con:
            con.executemany("INSERT INTO server_state (key, value) VALUES (?, ?)", keys.items())
        con.close()
        return path
    return run


@pytest.fixture
def st(ask):
    """Всё состояние новой базы: (таблица, ключ) → значение."""
    def run(path) -> dict[tuple[str, str], str]:
        tables = [r[0] for r in ask(path, "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'st\\_%' ESCAPE '\\'")]
        return {(t, k): v for t in tables for k, v in ask(path, f"SELECT key, value FROM {t}")}
    return run


SERVER = {name for name, form in FORMS.items() if "server" in form.roles}
LEGACY = {name for name in SERVER if FORMS[name].legacy}


# ── полнота ─────────────────────────────────────────────────────────────────

def test_every_form_of_the_server_has_exactly_one_fate():
    groups = [set(RULES), set(LEFT), set(st_routing.ROWS), LEGACY]
    assert set().union(*groups) == SERVER
    assert sum(map(len, groups)) == len(SERVER), "форма в двух группах"


def test_every_rule_writes_a_key_the_registry_gives_to_a_module_of_the_server():
    names = {f"agent.{d.name}" for d in roles.defs("server")} | {"agent.kernel"}
    for form, rule in RULES.items():
        rec = owners.load().find_state(named(form), table=rule.table)
        assert rec is not None, f"{form}: в {rule.table} такого ключа нет"
        assert owners.load().find("state", rule.table).owner in names, rule.table


def test_samples_cover_every_rule():
    assert set(SAMPLES) == set(RULES)


MADE = {"db_line", "gwlink_line_1", "gwlink_line_2", "bot_identity"}    # есть и без единого ключа 4.2.0


# ── перевод ─────────────────────────────────────────────────────────────────

def test_every_key_arrives_in_its_form(state, move_all, st):
    old = state({named(f): v for f, (v, _t, _w) in SAMPLES.items()})
    got = st(move_all(old, Window("awg1", "10.9.1")))
    for form, (value, table, want) in SAMPLES.items():
        has = got.pop((table, named(form)), None)
        assert has is not None, form
        assert (has == (value if want is ... else want)) if isinstance(want, str) or want is ... else json.loads(has) == want, form
    assert set(got) == {("st_slots", "gwlink_line_1"), ("st_slots", "gwlink_line_2"), ("st_channel_telegram", "bot_identity")}, "лишнее в состоянии"
    assert move_all.keys.by == {"moved": {f: 1 for f in RULES}}


def test_the_bot_is_on_before_telegram_answers(state, move_all, st):
    """Telegram в минуту переноса молчит: без записи 5.0.0 звала бы бота не настроенным и больше его не спросила."""
    got = st(move_all(state({})))
    assert json.loads(got["st_channel_telegram", "bot_identity"]) == {"on": True, "number": 123456789, "handle": "", "name": ""}


def test_every_record_says_when_it_was_moved(state, move_all, ask):
    new = move_all(state({"last_server_ok": "1", "db_line": "0" * 16}))
    assert set(ask(new, "SELECT updated_at FROM st_peers UNION SELECT updated_at FROM st_kernel UNION "
                        "SELECT updated_at FROM st_slots")) == {(AT,)}


def test_known_and_old_keys_stay_behind_with_their_values(state, move_all, st):
    secret = "DUMMY-stays-behind"
    old = state({named(f): secret for f in LEFT | LEGACY})
    new = move_all(old)
    assert {k for _t, k in st(new)} == MADE
    assert secret.encode() not in new.read_bytes()
    assert move_all.keys.by == {"left": {f: 1 for f in LEFT}, "legacy": {f: 1 for f in LEGACY}}


def test_the_password_of_a_gateway_mailbox_never_reaches_the_new_base(state, move_all):
    new = move_all(state({"gwkeep_1": j(KEEP), "gwlink_snap_1": j(SNAP), "backup_key": PASSWORD}))
    assert PASSWORD.encode() not in new.read_bytes() and b"gw_bot" not in new.read_bytes()


@pytest.mark.parametrize("key", ["gwcfg_gen_3", "gwkeep_29", "routing_gw_30_up_streak", "gwlink_snap_12"])
def test_a_key_of_a_slot_that_is_not_there_is_not_moved(state, move_all, st, ask, key):
    new = move_all(state({key: "1"}))
    assert {k for _t, k in st(new)} == MADE
    assert ask(new, "SELECT * FROM routing_slot") == [] and move_all.keys.count("slotless") == 1


@pytest.mark.parametrize("key, bad", [
    ("updates_muted", "yes"), ("rf_month_rx", "1.5"), ("rf_month_tx", "-1"), ("rf_total_sample", "7"), ("res_hi_cpu", "x"),
    ("last_monthly_reset", "2026-13"), ("service_down_since", "вчера"), ("admin_bootstrap_device", "17"),
    ("private_dns_decision", "maybe"), ("resolver_alerted", "2"), ("migration_ready_announced", "0"),
    ("routing_active_gateway", "one"), ("routing_switched_at", "1793881871"), ("gw_chport_cur", "70000"), ("gw_chport_prev", "8443"),
    ("gw_removed", "{}"), ("gwlink_own_lists", "[]"), ("gwcfg_gen_1", "x"), ("routing_gw_ping_1", "12"), ("gwlink_own_upto_1", "r1"),
    ("gwlink_i1_1", "[1]"), ("backup_event_due", j({"at": ISO, "why": [{"kind": "other"}]})),
    ("backup_event_due", j({"at": "x", "why": []})), ("routing_gw_1_up_streak", "x"), (f"rt_src_n:{FP}", "x"),
])
def test_a_crooked_value_is_a_refusal_that_names_the_key_but_not_the_value(state, move_all, key, bad, monkeypatch):
    monkeypatch.setattr(st_routing, "sources", lambda _conf: ("https://example.org/list",))
    monkeypatch.setattr(st_routing, "source_print", lambda _url: FP)
    with pytest.raises(MoveError) as e:
        move_all(state({key: bad}))
    assert e.value.why == "value" and e.value.what.startswith("server_state.") and bad not in str(e.value)


@pytest.mark.parametrize("key, bad", [
    ("last_backup", "2026-00"), ("backup_nokey_noticed", "x"), ("update_notified_tag", "latest"), ("gwlink_seen_1", "x"), ("gwlink_seen_1", "0001-01-01T00:00:00+05:00"),
    ("gwlink_snap_1", "[]"), ("gwlink_snap_1", "{"), ("gwkeep_1", '{"v": 1}'), ("gwlink_lists_1", "old text"),
    ("gwlink_own_rej_1", "x"), ("gwlink_lan_feeds_checked", "9" * 30), ("gwlink_lan_feeds_checked", ISO), ("db_line", "XYZ"),
])
def test_what_comes_anew_is_dropped_and_counted(state, move_all, st, key, bad):
    got = st(move_all(state({key: bad})))
    assert bad not in got.values() and {k for _t, k in got} == MADE
    assert move_all.keys.count("unread") == 1 and move_all.keys.count("moved") == 0


def test_moments_of_a_snapshot_leave_with_it(state, move_all, st):
    got = st(move_all(state({"gwlink_snap_1": "{", "gwlink_snap_at_1": ISO, "gwlink_snap_ts_1": ISO,
                             "gwlink_snap_2": j(SNAP), "gwlink_snap_at_2": ISO})))
    assert {k for _t, k in got if "snap" in k} == {"gwlink_snap_2", "gwlink_snap_at_2"}
    assert (move_all.keys.count("moved"), move_all.keys.count("unread")) == (2, 3)


def test_a_key_of_the_other_role_stays_behind_and_is_counted(state, move_all, st):
    got = st(move_all(state({"gw_traffic": "{}", "gw_mark_status": "x"})))
    assert {k for _t, k in got} == MADE
    assert move_all.keys.by == {"other": {"gw_traffic": 1, "gw_mark_status": 1}}


# ── правила с условием ──────────────────────────────────────────────────────

def test_the_line_of_the_base_is_the_old_one_or_a_new_one(state, move_all, st):
    assert st(move_all(state({"db_line": "fedcba9876543210"})))["st_kernel", "db_line"] == "fedcba9876543210"
    fresh = st(move_all(state({})))["st_kernel", "db_line"]
    assert len(fresh) == 16 and fresh != "fedcba9876543210"


@pytest.mark.parametrize("schedule, had, want", [
    ("never", {}, "1"), ("never", {"updates_muted": "0"}, "1"), ("Never", {"updates_muted": "1"}, "1"),
    ("day", {}, None), ("day", {"updates_muted": "0"}, "0"), ("day", {"updates_muted": "1"}, "1"),
])
def test_checks_switched_off_by_schedule_stay_off(state, move_all, st, schedule, had, want):
    got = st(move_all(state(had), conf={"updates": {"poll_schedule": schedule}}))
    assert got.get(("st_updates", "updates_muted")) == want


def test_readiness_is_said_only_about_a_window(state, move_all, st):
    assert ("st_migration", "migration_ready_announced") not in st(move_all(state({"migration_ready_announced": "1"})))


def test_no_reason_for_a_copy_the_old_release_writes_is_a_refusal(state, move_all, st):
    """Виды — все, какие называет код 4.2.0 (`domain/notices/backup.py`, `_EVENT_TAIL`)."""
    kinds = ["rekey", "assign", "replace", "remove", "token", "chport", "host", "reserve", "keep"]
    got = st(move_all(state({"backup_event_due": j({"at": ISO, "why": [{"kind": k} for k in kinds]})})))
    assert [w["kind"] for w in json.loads(got["st_backups", "backup_event_due"])["why"]] \
        == ["rekey", "assign", "replace", "remove", "chport", "host", "keep"]


def test_a_gateway_that_asked_but_never_edited_is_no_refusal(state, move_all, st):
    got = st(move_all(state({"gwlink_own_upto_1": " 0", "gwlink_own_upto_2": "r1 0"})))
    assert ("st_slots", "gwlink_own_upto_1") not in got and got["st_slots", "gwlink_own_upto_2"] == "r1 0"


@pytest.mark.parametrize("said, ok", [(True, True), (False, False), (1, False), ("да", False), (None, False)])
def test_only_a_plain_yes_of_the_gateway_is_a_yes(state, move_all, st, said, ok):
    got = st(move_all(state({"gwlink_lists_1": j({**ACK, "ok": said})})))
    assert json.loads(got["st_slots", "gwlink_lists_1"])["ok"] is ok


def test_an_offer_never_tried_arrives_without_a_count(state, move_all, st):
    got = st(move_all(state({"gwlink_i1_1": j({"want": "<b 0x01>"})})))
    assert json.loads(got["st_slots", "gwlink_i1_1"]) == {"want": "<b 0x01>", "rid": ""}


def test_a_block_with_the_month_alone_keeps_the_month(state, move_all, st):
    got = st(move_all(state({"gwkeep_1": j({"traffic": KEEP["traffic"]})})))
    assert json.loads(got["st_slots", "gwkeep_1"]) == {"traffic": KEEP["traffic"]}


def test_a_number_too_long_for_the_base_is_a_refusal(state, move_all):
    with pytest.raises(MoveError) as e:
        move_all(state({"routing_gw_1_up_streak": "9" * 30}))
    assert (e.value.what, e.value.why) == ("routing_slot", "value")


@pytest.mark.parametrize("kind", ["reserve", "token"])
def test_a_copy_wanted_only_for_what_is_gone_is_not_wanted(state, move_all, st, kind):
    due = j({"at": ISO, "why": [{"kind": kind}]})
    assert ("st_backups", "backup_event_due") not in st(move_all(state({"backup_event_due": due})))


@pytest.mark.parametrize("slot, kept", [("1", True), ("2", True), ("3", False), ("29", False), ("30", False)])
def test_only_an_existing_slot_stays_chosen(state, move_all, st, slot, kept):
    got = st(move_all(state({"routing_active_gateway": slot, "routing_manual_hold": slot})))
    assert (got.get(("st_routing", "routing_active_gateway")) == slot) is kept
    assert (got.get(("st_routing", "routing_manual_hold")) == slot) is kept


def test_without_slots_the_link_word_is_left_alone(state, move_all, st):
    assert st(move_all(state({"routing_link_ok": "1"}, "DELETE FROM gateways")))["st_routing", "routing_link_ok"] == "1"


# ── строки вместо ключей ────────────────────────────────────────────────────

def test_the_life_of_a_slot_becomes_a_row_and_nothing_was_said_about_it(state, move_all, ask):
    new = move_all(state({"routing_gw_1_up_streak": "3", "routing_gw_1_announced": "1", "routing_gw_1_down_since": "",
                          "routing_gw_2_down_since": "1793881871", "routing_gw_3_up_streak": "2"}))
    assert ask(new, "SELECT * FROM routing_slot ORDER BY slot_id") == [(1, 3, "0", ""), (2, 0, "0", "1793881871")]
    assert (move_all.keys.count("moved"), move_all.keys.count("slotless")) == (3, 1)


def _src(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:12]


def test_sources_get_their_addresses_back(state, move_all, ask):
    a, b, c = "https://a.example/l", "https://b.example/l", "https://c.example/l"
    keys = {f"rt_src_n:{_src(a)}": "638", f"rt_src_bad2:{_src(a)}": "down", f"rt_src_err:{_src(a)}": "старый текст",
            f"rt_src_fails:{_src(a)}": "4", f"rt_src_said:{_src(a)}": "gone", f"rt_src_bad2:{_src(b)}": "weird",
            f"rt_src_n:{FP}": "5"}
    new = move_all(state(keys), conf={"app": {"routing": {"lists_home_urls": [a, b, a, c]}}})
    assert ask(new, "SELECT * FROM routing_source ORDER BY url") == [(a, 638, "down", "", 4, "gone"), (b, 0, "", "", 0, "")]
    assert (move_all.keys.count("moved"), move_all.keys.count("left")) == (6, 1), "источник, которого нет в настройках, остаётся"


def test_an_empty_list_of_sources_means_the_default_of_the_old_release(state, move_all, ask):
    new = move_all(state({f"rt_src_n:{_src(u)}": "7" for u in HOME_URLS}), conf={"app": {"routing": {"lists_home_urls": []}}})
    assert {r[0] for r in ask(new, "SELECT url FROM routing_source")} == set(HOME_URLS)


def test_two_addresses_with_one_print_are_a_refusal(state, move_all, monkeypatch):
    monkeypatch.setattr(st_routing, "source_print", lambda _url: FP)
    with pytest.raises(MoveError) as e:
        move_all(state({}))
    assert e.value.what == "app.routing.lists_home_urls"


# ── глазами 5.0.0 ───────────────────────────────────────────────────────────

@pytest.fixture
def slots(old420, move_all):
    """Состояние слотов, прочитанное модулем 5.0.0 из перенесённого набора `gateways`."""
    return SlotState(Kernel(move_all(old420("gateways"))), owner="slots", strict=True)


def test_every_gateway_is_shown_as_waiting_for_the_release(slots):
    for n in (1, 2):
        line = slots.line(n)
        assert line is not None
        assert (line.version, line.line, line.need, line.gateway, line.since, line.told) == (None, None, "5.0.0", True, AT, False)


def test_the_snapshot_is_already_in_the_form_the_product_keeps(slots):
    for n in (1, 2):
        stored = slots.snap_stored(n)
        assert stored and wsnap.sanitize(stored) == stored
        assert slots.snap(n).agent_version == "4.2.0"
    assert wsnap.sanitize(SAMPLES["gwlink_snap_<N>"][2]) == SAMPLES["gwlink_snap_<N>"][2]


def test_the_print_of_a_kept_block_is_the_one_the_product_counts(slots):
    block = slots.obj("gwkeep", 1)
    assert block["items"] == {"fw": {"SSH_FILTER": "0", "SSH_ALLOW": ""}} and set(block) == {"v", "hash", "at", "got", "agent", "dev", "items"}
    assert block["hash"] == wkeep.print_(wkeep.clean(block["items"])) != "3a6f8daa569db210"


def test_the_written_json_is_what_the_product_would_write(slots):
    for name in ("gwlink_snap", "gwkeep", "gwlink_line"):
        assert slots.put_json(name, slots.obj(name, 1), 1) is False, f"{name}: перезапись того же — уже новая запись"
