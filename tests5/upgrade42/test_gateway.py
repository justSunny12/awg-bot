"""База шлюза: один участник — терминал хоста, а состояние 5.0.0 читает своими же модулями.

Цена ошибки: счёт месяца, начатый заново; своя правка списков, принятая сервером за повтор; отпечаток фидов без самих
фидов — локальная сеть без списков, пока они не сменятся; «линк снова в порядке» о том, о чём не тревожили; пароль почты,
осевший в новой базе.
"""
from __future__ import annotations

import json
import sqlite3

import pytest

from awgbot.agent import roles
from awgbot.agent.gw.channel import server as said
from awgbot.agent.gw.mon.store import Store as MonStore
from awgbot.agent.gw.own.store import Store as OwnStore
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.proto import owners
from awgbot.upgrade42.catalog.state import FORMS
from awgbot.upgrade42.errors import MoveError
from awgbot.upgrade42.move.db import NewBase
from awgbot.upgrade42.rules.gateway import LEFT, RULES, WHOLE, around, gateway
from awgbot.upgrade42.rules.keys import Around
from awgbot.upgrade42.source import interfaces
from awgbot.upgrade42.source.db import Base
from awgbot.upgrade42.source.state import read

from .conftest import AT

ISO = "2026-11-05T15:31:16+03:00"
H = "ab" * 32
SECRET = "DUMMY-stays-behind"


def j(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


TRAFFIC = {"month": "2026-11", "rx": 5, "tx": 6, "last_rx": 7, "last_tx": 8}
COUNTERS = {"lan": 10, "lan_at": ISO, "dns": 0, "dns_at": ISO}
BASE = {"gen": "56eabcce", "ver": 2, "hash": H, "items": {"example.org": "vpn", "example.com": "ru"}}
PENDING = {"run": "r1", "n": 9, "ev": [[8, "b.example", "del", False], [9, "a.example", "vpn", True]], "sent_at": ISO}
SMB = [{"t": "_smb._tcp", "n": "nas", "h": "nas", "p": 445, "a": "192.0.2.9"}]
SENT = {"at": ISO, "due": 19794, "sum": 11, "month": "2026-11"}
# форма → (значение 4.2.0, таблица, ключ 5.0.0, значение 5.0.0); `...` — то же
SAMPLES: dict[str, tuple[str, str, str, object]] = {
    "db_line": ("0123456789abcdef", "st_kernel", "db_line", ...), "host_boot_id": ("boot", "st_health", "host_boot_id", ...),
    "gwst_hi_<r>": ("3", "st_health", "res_hi_ram", ...), "gwst_lo_<r>": ("1", "st_health", "res_lo_ram", ...),
    "gwst_armed_<r>": ("1", "st_health", "res_alert_ram", ...),
    "gw_traffic": (j(TRAFFIC), "st_gw_host", "month", TRAFFIC),
    "gw_keep_traffic_got": ("2026-11", "st_gw_host", "month_got", ...),
    "gw_bundle_issued_at": ("1793881876", "st_gw_host", "issued_at", ISO),
    "gw_ssh_port_seen": ("2222", "st_gw_sshaccess", "port_seen", ...),
    "gw_lan_counters": (j(COUNTERS), "st_gw_lan", "counters", COUNTERS),
    "gw_lan_lists_fails": ("0", "st_gw_lan", "lists_fails", {"n": 0}),
    "gw_own_base": (j(BASE), "st_gw_own", "base", BASE), "gw_own_pending": (j(PENDING), "st_gw_own", "pending", PENDING),
    "gw_own_fp": (H, "st_gw_own", "files_print", ...),
    "gw_own_rej": (j([["a.example", "не домен"], ["b.example", "хост сервера"], ["c.example", "максимум 500 доменов"],
                      ["d.example", "иная причина"]]), "st_gw_own", "rejected",
                   [["a.example", "not_domain"], ["b.example", "server_host"], ["c.example", "limit"], ["d.example", "unknown"]]),
    "gw_svc_local": (j(SMB), "st_gw_svc", "local", SMB),
    "gw_keep_synced": ("1", "st_gw_keep", "synced", ...), "gw_keep_fw_pending": ("1", "st_gw_keep", "fw_pending", ...),
    "gw_keep_traffic": (j(SENT), "st_gw_keep", "sent", SENT),
    "agent_first_start_at": (ISO, "st_gw_join", "first_start", ...),
    "gwlink_installed_sent": (ISO, "st_gw_join", "installed_sent", ...),
}
PARAM = {"r": "ram", "s": "lan", "chat": "-100", "mid": "7", "snap": "abcdefghij"}
GATEWAY = {name for name, form in FORMS.items() if "gateway" in form.roles}
LEGACY = {name for name in GATEWAY if FORMS[name].legacy}


def named(form: str) -> str:
    for p, v in PARAM.items():
        form = form.replace(f"<{p}>", v)
    return form


@pytest.fixture
def move(base420, edit, tmp_path):
    """Набор `gateway_host` (с `keys` — состояние теста вместо своего) → путь к новой базе; судьбы — `move.keys`."""
    def run(keys: dict[str, str] | None = None, linked: bool = False):
        old = base420("gateway_host")
        if keys is not None:
            edit(old, "DELETE FROM server_state")
            con = sqlite3.connect(old)
            with con:
                con.executemany("INSERT INTO server_state (key, value) VALUES (?, ?)", keys.items())
            con.close()
        new = tmp_path / "agent.db"
        new.unlink(missing_ok=True)
        with NewBase(new, "gateway") as out, Base(old) as base:
            moved = gateway(read(base), Around(at=AT, linked=linked))
            for rows in moved.rows:
                out.put(rows)
        run.keys = moved.keys
        return new
    return run


@pytest.fixture
def st(ask):
    """Всё состояние новой базы, кроме линии: (таблица, ключ) → значение."""
    def run(path) -> dict[tuple[str, str], str]:
        tables = [r[0] for r in ask(path, "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'st\\_%' ESCAPE '\\'")]
        return {(t, k): v for t in tables for k, v in ask(path, f"SELECT key, value FROM {t}") if k != "db_line"}
    return run


# ── полнота ─────────────────────────────────────────────────────────────────

def test_every_form_of_the_gateway_has_exactly_one_fate():
    groups = [set(RULES), set(LEFT), set(WHOLE), LEGACY]
    assert set().union(*groups) == GATEWAY
    assert sum(map(len, groups)) == len(GATEWAY), "форма в двух группах"
    assert set(SAMPLES) == set(RULES)


def test_every_record_is_one_the_registry_gives_to_a_module_of_the_gateway(move, st):
    names = {f"agent.{d.name}" for d in roles.defs("gateway")} | {"agent.kernel"}
    keys = {named(f): v for f, (v, *_rest) in SAMPLES.items()} | {"gwlink_role": "active", "gwst_hi_lan": "1"}
    got = st(move(keys))
    assert {t for t, _k in got} >= {"st_gw_channel", "st_gw_mon", "st_gw_host", "st_health"}
    for table, key in got:
        assert owners.load().find_state(key, table=table) is not None, f"{table}.{key}"
        assert owners.load().find("state", table).owner in names, table


# ── участник ────────────────────────────────────────────────────────────────

def test_the_only_one_there_is_the_terminal_of_the_host(move, ask):
    new = move()
    assert ask(new, "SELECT id, name, created_at FROM participants") == [(1, "", AT)]
    assert ask(new, "SELECT participant_id, provider, subject, label, handle, seen_at, seen_by, created_at FROM identities") \
        == [(1, "cli", "root", "", "", None, None, AT)]
    assert ask(new, "SELECT * FROM participant_roles") == [(1, "admin")]


# ── перевод ─────────────────────────────────────────────────────────────────

def test_every_key_arrives_in_its_form(move, st, ask):
    new = move({named(f): v for f, (v, *_rest) in SAMPLES.items()})
    got = st(new)
    for form, (value, table, key, want) in SAMPLES.items():
        if form == "db_line":
            assert ask(new, "SELECT value, updated_at FROM st_kernel WHERE key = 'db_line'") == [(value, AT)]
            continue
        has = got.pop((table, key), None)
        assert has is not None, form
        assert (has == (value if want is ... else want)) if want is ... or isinstance(want, str) else json.loads(has) == want, form
    assert not got, "лишнее в состоянии"
    assert move.keys.by == {"moved": {f: 1 for f in RULES}}


def test_known_and_old_keys_stay_behind_with_their_values(move, st):
    new = move({named(f): SECRET for f in LEFT | LEGACY})
    assert st(new) == {} and SECRET.encode() not in new.read_bytes()
    assert move.keys.by == {"left": {f: 1 for f in LEFT}, "legacy": {f: 1 for f in LEGACY}}


def test_a_live_installation_moves_whole_and_leaves_its_passwords(move, st, ask):
    new = move()
    assert st(new) == {
        ("st_gw_join", "first_start"): ISO, ("st_gw_keep", "synced"): "1",
        ("st_gw_keep", "sent"): '{"at": "2026-11-05T15:31:16+03:00", "due": 19794, "month": "", "sum": 0}'}
    assert ask(new, "SELECT value FROM st_kernel WHERE key = 'db_line'") == [("ea7fdb77bc2ed9cb",)]
    for word in (b"DUMMY-pass", b"DUMMY-own", b"own@example.net", b"box@example.org", b"100000001"):
        assert word not in new.read_bytes()


def test_what_the_server_had_sent_is_sent_again(move, st):
    """Отпечаток без файлов на новом месте — и сервер счёл бы присланное доставленным."""
    sent = {"gwlink_lists_hash": H, "gwlink_lists_at": "1793881876", "gwlink_lists_confirmed": "1793881876",
            "gw_peer_svc": j({"hash": H, "items": SMB}), "gw_peer_svc_pending": j({"hash": H, "items": SMB}),
            "gw_own_defer": j({**BASE, "items": [["a.example", "vpn"]], "upto": ["", 0]}), "gw_own_err": "ошибка записи файла: нет места на диске"}
    assert st(move(sent)) == {} and move.keys.count("left") == len(sent)


@pytest.mark.parametrize("key, bad", [
    ("gw_traffic", "[]"), ("gw_traffic", j({**TRAFFIC, "month": ""})), ("gw_traffic", j({**TRAFFIC, "rx": -1})),
    ("gw_traffic", j({**TRAFFIC, "last_tx": "8"})), ("gw_keep_traffic_got", "2026-13"), ("gw_bundle_issued_at", ISO),
    ("gw_ssh_port_seen", "0"), ("gw_own_base", j({**BASE, "items": {"a.example": "del"}})), ("gw_own_base", j({**BASE, "ver": "2"})),
    ("gw_own_base", j({**BASE, "hash": "Z"})), ("gw_own_base", j({**BASE, "items": []})), ("gw_own_base", j({**BASE, "gen": 5})),
    ("gw_own_pending", j({**PENDING, "n": None})), ("gw_own_pending", j({**PENDING, "ev": [[1, "a.example", "other", False]]})),
    ("gw_own_pending", j({**PENDING, "ev": [[1, "a.example", "vpn"]]})), ("gw_own_pending", j({**PENDING, "sent_at": "вчера"})),
    ("gw_own_pending", j({**PENDING, "ev": [["1", "a.example", "vpn", False]]})), ("gw_own_pending", j({**PENDING, "run": None})),
    ("gw_own_pending", j({**PENDING, "ev": [[1, "a.example", "vpn", 0]]})),
    ("gw_keep_synced", "0"), ("gw_keep_fw_pending", "yes"), ("agent_first_start_at", "x"), ("gwlink_installed_sent", "x"),
    ("gwst_hi_cpu", "x"), ("gwst_armed_disk", "2"), ("gwst_hi_lan", "-1"), ("gwst_lo_temp", "1.5"), ("gwst_armed_power", "да"),
])
def test_a_crooked_value_is_a_refusal_that_names_the_key_but_not_the_value(move, key, bad):
    with pytest.raises(MoveError) as e:
        move({key: bad})
    assert e.value.why == "value" and e.value.what.startswith("server_state.") and bad not in str(e.value)


@pytest.mark.parametrize("key, bad", [
    ("gw_lan_counters", j({"lan": -1})), ("gw_lan_counters", j({"lan": 1, "lan_at": "x"})), ("gw_lan_lists_fails", "x"),
    ("gw_own_fp", "Z"), ("gw_own_rej", j([["a.example"]])), ("gw_own_rej", "{}"), ("gw_svc_local", j([{"t": "x"}])),
    ("gw_svc_local", j([{**SMB[0], "p": "445"}])), ("gw_keep_traffic", j({**SENT, "at": "x"})), ("gw_keep_traffic", j({**SENT, "month": "x"})),
    ("gw_keep_traffic", j({**SENT, "due": None})),
])
def test_what_comes_anew_is_dropped_and_counted(move, st, key, bad):
    assert st(move({key: bad})) == {} and move.keys.count("unread") == 1 and move.keys.count("moved") == 0


# ── правила с условием ──────────────────────────────────────────────────────

def test_values_the_old_release_writes_in_ordinary_life_are_no_refusal(move, st):
    """Правок ещё не было; роутер молчит с первого такта; счёт до первого замера; метки выпуска нет."""
    got = st(move({"gw_own_pending": j({"run": "r1", "n": 4, "ev": []}), "gw_lan_counters": j({"lan": 0, "lan_at": "", "dns": 3, "dns_at": ISO}),
                   "gw_traffic": j({"month": "2026-11", "rx": 0, "tx": 0}), "gw_bundle_issued_at": "0", "gw_own_rej": "[]",
                   "gw_own_base": j({**BASE, "hash": "", "items": {}}), "gw_svc_local": "[]"}))
    assert {k: json.loads(v) for (_t, k), v in got.items()} == {
        "pending": {"run": "r1", "n": 4, "ev": []}, "counters": {"lan": 0, "dns": 3, "dns_at": ISO},
        "month": {**TRAFFIC, "rx": 0, "tx": 0, "last_rx": 0, "last_tx": 0}, "base": {**BASE, "hash": "", "items": {}}, "local": []}
    assert move.keys.by["left"] == {"gw_bundle_issued_at": 1, "gw_own_rej": 1}


@pytest.mark.parametrize("had, linked, want", [({}, True, "1"), ({}, False, None), ({"gw_keep_synced": "1"}, False, "1"),
                                               ({"gw_keep_synced": "1"}, True, "1")])
def test_a_gateway_with_a_link_is_not_a_new_empty_one(move, st, had, linked, want):
    assert st(move(had, linked)).get(("st_gw_keep", "synced")) == want


def _host(link: interfaces.Iface | None) -> interfaces.Gateway:
    return interfaces.Gateway("awg-link", link, "", None, None, "", ())


def test_a_link_is_a_conf_with_the_server_in_it():
    peer = interfaces.Peer(*("x" for _ in interfaces.Peer._fields))
    bare = interfaces.Iface("/x", (), None, "p", ())
    assert [around(_host(i), AT).linked for i in (None, bare, bare._replace(peers=(peer,)))] == [False, False, True]


# ── что сервер сказал о себе ────────────────────────────────────────────────

SAID = {"gwlink_role": "standby", "gwlink_standby": "1", "gwlink_slot_name": "и" * 80, "gwlink_server_version": "4.2.0",
        "gwlink_lan_virtual": "10.77.0.0/24 10.78.0.0/16"}


def test_words_of_the_server_become_one_record_the_product_reads(move, st):
    rec = json.loads(st(move(SAID))["st_gw_channel", "server"])
    got = said.of(rec)
    assert (got.role, got.standby, got.slot_name, got.version) == ("standby", True, "и" * 64, "4.2.0")
    assert [str(n) for n in got.lan_virtual] == ["10.77.0.0/24", "10.78.0.0/16"] and rec["turn"] == 0
    assert rec["slot_name"] == "и" * 64
    assert set(rec) == {"role", "standby", "slot_name", "version", "lan_virtual", "turn"}
    assert move.keys.by == {"moved": {f: 1 for f in SAID}}


@pytest.mark.parametrize("key, value, field, want, fate", [
    ("gwlink_role", "active", "role", "active", "moved"), ("gwlink_role", "other", "role", None, "moved"),
    ("gwlink_standby", "0", "standby", False, "moved"), ("gwlink_standby", "x", "standby", None, "moved"),
    ("gwlink_server_version", "old", "version", None, "moved"), ("gwlink_server_version", "4.2.0.1", "version", "4.2.0.1", "moved"),
    ("gwlink_lan_virtual", "10.77.0.0/24 10.0.0.0/8 10.78.0.1/24 x 10.77.0.0/24", "lan_virtual", ["10.77.0.0/24"], "unread"),
    ("gwlink_lan_virtual", "10.76.0.0/15 10.77.0.0/30 10.78.0.0/31 10.79.0.1/32", "lan_virtual", ["10.77.0.0/30"], "unread"),
    ("gwlink_lan_virtual", "10.77.0.0/24 10.77.0.0/24", "lan_virtual", ["10.77.0.0/24"], "moved"),
    ("gwlink_lan_virtual", " ".join(f"10.{n}.0.0/16" for n in range(65)), "lan_virtual", [f"10.{n}.0.0/16" for n in range(64)], "unread"),
])
def test_what_the_server_did_not_say_clearly_is_not_said(move, st, key, value, field, want, fate):
    empty = {"role": None, "standby": None, "slot_name": "", "version": None, "lan_virtual": [], "turn": 0}
    assert json.loads(st(move({key: value}))["st_gw_channel", "server"]) == {**empty, field: want}
    assert move.keys.by == {fate: {key: 1}}


# ── серии монитора ──────────────────────────────────────────────────────────

def _check(name: str, ok: bool | None = False, group: str = "") -> dict[str, object]:
    return {"name": name, "ok": ok, "detail": "", "group": group, "off": False}


def test_three_keys_of_a_series_become_one_record(move, st):
    got = st(move({"gwst_hi_lan": "3", "gwst_lo_lan": "0", "gwst_armed_lan": "1", "gwst_lo_temp": "2", "gwst_armed_power": "0",
                   "gwst_hi_link": "5", "gwst_lo_link": "x", "gwst_armed_link": "1"}))
    assert {k: json.loads(v) for (_t, k), v in got.items()} == {
        "series:lan": {"hi": 3, "lo": 0, "armed": True}, "series:temp": {"hi": 0, "lo": 2, "armed": False},
        "series:power": {"hi": 0, "lo": 0, "armed": False}}
    assert (move.keys.count("moved"), move.keys.count("left")) == (5, 3)


WAS = {"hi": 4, "lo": 0, "armed": True}
ZERO = {"hi": 0, "lo": 0, "armed": False}
OUT, UNIT = _check("выход наружу"), _check("автозапуск обвязки")


@pytest.mark.parametrize("checks, plumbing", [
    ([OUT], ZERO), ([OUT, _check("резолвер", group="lan"), _check("x", group="svc"), _check("y", group="own"), _check("z", group="rsv")], ZERO),
    ([OUT, _check("линк", None)], ZERO), ([OUT, UNIT], WAS), ([UNIT], WAS), ([], WAS), ([_check("выход наружу", True)], WAS), (None, ZERO), ("{", ZERO),
])
def test_the_way_out_is_no_longer_a_fault_of_the_plumbing(move, st, checks, plumbing):
    keys = {"gwst_hi_plumbing": "4", "gwst_lo_plumbing": "0", "gwst_armed_plumbing": "1", "gwst_hi_egress": "6"}
    if checks is not None:
        keys["gw_status"] = checks if isinstance(checks, str) else j({"checks": checks})
    got = st(move(keys))
    assert json.loads(got["st_gw_mon", "series:plumbing"]) == plumbing
    only_out = plumbing == ZERO and isinstance(checks, list)
    assert json.loads(got["st_gw_mon", "series:egress"]) == {"hi": 6, "lo": 0, "armed": only_out}


@pytest.mark.parametrize("told", [False, True])
def test_the_way_out_is_restored_aloud_only_if_its_loss_was(move, st, told):
    got = st(move({"gwst_hi_plumbing": "1", "gwst_armed_egress": str(int(told)), "gwst_hi_egress": "1", "gw_status": j({"checks": [OUT]})}))
    assert json.loads(got["st_gw_mon", "series:egress"]) == {"hi": 1, "lo": 0, "armed": told}


def test_a_snapshot_alone_makes_no_series(move, st):
    assert st(move({"gw_status": j({"checks": [OUT]})})) == {}


# ── глазами 5.0.0 ───────────────────────────────────────────────────────────

def test_modules_of_the_product_read_the_same_and_would_write_the_same(move):
    new = move({"gwst_hi_lan": "3", "gwst_armed_lan": "1", "gw_own_base": j(BASE), "gw_own_pending": j(PENDING)})
    mon, own = MonStore(Kernel(new), clock=Clock()), OwnStore(Kernel(new), clock=Clock())
    streak, armed = mon.series("lan")
    assert (streak.hi, streak.lo, armed) == (3, 0, True)
    assert own.obj("base") == BASE and own.obj("pending") == PENDING
    was = new.read_bytes()
    with own.tx():
        own.put("base", BASE)
        own.put("pending", PENDING)
    with mon._kernel.tx(owner="gw.mon"):
        mon.series_put("lan", streak)
    con = sqlite3.connect(new)
    assert was and con.execute("SELECT DISTINCT updated_at FROM st_gw_own UNION SELECT updated_at FROM st_gw_mon").fetchall() == [(AT,)]
    con.close()
