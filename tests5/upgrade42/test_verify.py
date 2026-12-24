"""Сверка: всё верно собранное сходится, любая порча названа своим пунктом, а значений в словах нет.

Цена ошибки: сверка, которая согласна с чем угодно, пропустила бы потерянных людей на живой сервер; сверка, не согласная с
верным, не дала бы перейти никому.
"""
from __future__ import annotations

import ast
import grp
import json
import os
import pwd
import shutil
import sqlite3
from datetime import datetime, timezone

import pytest

from awgbot.upgrade42 import __main__ as entry
from awgbot.upgrade42 import verify as whole
from awgbot.upgrade42.catalog.state import FORMS
from awgbot.upgrade42.move import run as build
from awgbot.upgrade42.rules import gateway, server
from awgbot.upgrade42.site import DB, conf, role, site
from awgbot.upgrade42.source.files import Tree
from awgbot.upgrade42.verify import placed, state, verify
from tests5.kit.arch import ROOT as REPO
from tests5.upgrade42 import test_gateway, test_keys
from tests5.upgrade42.conftest import FULL, SETS

NOW = datetime(2026, 12, 20, 1, 0, tzinfo=timezone.utc)
QUIET = [n for n in SETS if not n.startswith("pair_")]
ISO = test_keys.ISO


def at(h):
    tree = Tree(h.root)
    found = conf(tree)
    return site(h.root, tree, found, role(found))


@pytest.fixture
def made(at_host, tmp_path):
    """Набор, собранный рядом: `made("users", "SQL…", keys={…})` → (хост, выход); `full` — `users` со всеми таблицами."""
    def run(name: str, *sql: str, keys: dict[str, str] | None = None, prepare=lambda h: None):
        h, out = at_host("users" if name == "full" else name), tmp_path / "stage"
        h.sql(*(FULL if name == "full" else ()), *sql)
        con = sqlite3.connect(h.db)
        with con:
            con.executemany("INSERT OR REPLACE INTO server_state (key, value) VALUES (?, ?)", (keys or {}).items())
        con.close()
        prepare(h)
        build.run(at(h), out, NOW)
        return h, out
    return run


def said(h, out) -> list[str]:
    return [str(d) for d in verify(at(h), out)]


def samples(of) -> dict[str, str]:
    return {of.named(form): value for form, (value, *_rest) in of.SAMPLES.items()}


# ── верное сходится ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", [*QUIET, "full"])
def test_every_set_agrees(made, name):
    h, out = made(name)
    assert said(h, out) == []
    assert sorted(p.name for p in out.iterdir()) == [".awg-u42", "counts", "done", "host", "owners", "report.txt", "root", "was.db"]
    assert (out / "was.db").stat().st_mode & 0o777 == 0o600


WORDS = {"gwlink_role": "active", "gwlink_standby": "0", "gwlink_slot_name": "дом", "gwlink_server_version": "4.2.0",
         "gwlink_lan_virtual": "10.64.0.0/24 10.64.0.0/24 nonsense 10.0.0.0/8"}
SERIES = {"gwst_hi_plumbing": "3", "gwst_armed_plumbing": "1", "gwst_lo_lan": "2", "gwst_hi_link": "5"}
OUTWARD = json.dumps({"checks": [{"name": "выход наружу", "ok": False, "group": "base"}, {"name": "x", "ok": False, "group": "lan"}]})
BROKEN = json.dumps({"checks": [{"name": "форвардинг", "ok": False, "group": "base"}]})


@pytest.mark.parametrize("name, keys", [
    ("gateways", samples(test_keys)),
    ("gateways", {k: "не по форме" for k in ("last_backup", "gwlink_snap_2", "gwkeep_2", "gwlink_lists_2", "gwlink_seen_1", "db_line")}),
    ("gateways", {"routing_active_gateway": "30", "routing_gw_29_up_streak": "3", "gwlink_own_upto_1": " 0"}),
    ("gateway_host", samples(test_gateway)),
    ("gateway_host", {**WORDS, **SERIES, "gw_status": OUTWARD}), ("gateway_host", {**SERIES, "gw_status": BROKEN}),
    ("gateway_host", {"gw_bundle_issued_at": "0", "gw_lan_counters": "[]", "gw_status": "{"}),
])
def test_every_form_agrees(made, name, keys):
    assert said(*made(name, keys=keys)) == []


def test_a_window_and_changed_settings_agree(made):
    def prepare(h):
        h.setting("ssh_allow: []", 'ssh_allow: ["2001:db8::1", "192.0.2.7"]')
        h.setting('protocol_id: "amnezia-awg2"', 'protocol_id: ""')
        h.put("/etc/awg-bot/conf/mine.yaml", "colour: blue\napi_token: DUMMY\n")
        h.put("/etc/awg-bot/awg.state", "AWG_GENERATION_APPLIED=2\nAWG_GENERATION_TARGET=3\n")
        h.put("/var/lib/awg-bot/lan-feeds.json", json.dumps({"hash": "ab" * 32, "domains": "a", "nets": "", "fetched_at": ISO}))
    h, out = made("gateways", keys={"gwlink_lan_feeds_at": "1793881876", "gwlink_lan_feeds_checked": "1793881876"}, prepare=prepare)
    assert said(h, out) == []
    (out / "root/var/lib/awg-bot/lan-feeds.json").write_text(json.dumps({"hash": "cd" * 32, "domains": "a", "nets": "", "at": ISO}))
    (out / "root/etc/awg-bot/awg.state").write_text("AWG_GENERATION_APPLIED=2\nAWG_GENERATION_TARGET=3\n")
    (out / "root/etc/awg-bot/agent/unknown-4.2.yaml").write_text("mine:\n  colour: red\n  api_token: DUMMY\n")
    assert said(h, out) == ["V-18 awg.state", "V-29 /var/lib/awg-bot/lan-feeds.json", "V-29 mine.api_token", "V-29 mine.colour"]


def test_the_bot_may_work_between_the_build_and_the_check(made):
    h, out = made("users")
    h.sql("UPDATE traffic_samples SET last_rx = last_rx + 1", "DELETE FROM devices WHERE id = 2")
    assert said(h, out) == [], "сверяют с тем снимком, с которого собрано"


def test_the_build_reads_the_same_moment_as_the_check(at_host, tmp_path, monkeypatch):
    h, out, read = at_host("users"), tmp_path / "stage", []
    monkeypatch.setattr(build, "_server", lambda _site, base, *_rest: read.append(base._path) or ())
    build.run(at(h), out, NOW)
    assert read == [out / "was.db"]


# ── порча названа ───────────────────────────────────────────────────────────

SPOILT = [
    ("full", "PRAGMA user_version = 7", "V-3 user_version"),
    ("full", "PRAGMA foreign_keys = OFF; DELETE FROM clients WHERE id = 3", "V-2 devices"),
    ("full", "UPDATE clients SET name = 'DUMMY' WHERE id = 3", "V-4 clients.name"),
    ("full", "UPDATE clients SET participant_id = NULL WHERE id = 3", "V-5 clients.participant_id"),
    ("full", "UPDATE participants SET created_at = 'DUMMY' WHERE id = 2", "V-5 participants.created_at"),
    ("full", "UPDATE identities SET label = 'DUMMY' WHERE provider = 'telegram' AND participant_id = 2", "V-6 identities.label"),
    ("full", "UPDATE identities SET seen_by = 'telegram:1' WHERE provider = 'telegram'", "V-7 identities.seen_by"),
    ("full", "UPDATE identities SET seen_at = '1' WHERE provider = 'telegram'", "V-7 identities.seen_at"),
    ("full", "UPDATE participant_roles SET participant_id = participant_id + 1", "V-8 participant_roles"),
    ("full", "UPDATE claims SET target_id = target_id + 1000", "V-9 claims.target_id"),
    ("full", "UPDATE devices SET address = '10.8.1.250' WHERE id = 2", "V-10 devices.address"),
    ("full", "UPDATE devices SET holder_client_id = 1 WHERE id = 2", "V-10 devices.holder_client_id"),
    ("gateways", "UPDATE devices SET is_gateway = 0", "V-11 devices.is_gateway"),
    ("full", "INSERT INTO block_device VALUES (2, 64)", "V-12 block_device"),
    ("full", "INSERT INTO block_device VALUES (2, 64)", "V-13 block_device"),
    ("full", "UPDATE client_block_histories SET block_reason = 99 WHERE id = 2", "V-14 client_block_histories"),
    ("full", "DELETE FROM device_block_histories", "V-14 device_block_histories"),
    ("full", "UPDATE device_quota_histories SET traffic_limit = 1", "V-14 device_quota_histories"),
    ("full", "UPDATE clients_histories SET who = 'telegram:1'", "V-15 clients_histories.who"),
    ("full", "DELETE FROM client_pause_histories", "V-15 client_pause_histories"),
    ("full", "UPDATE device_traffic SET rf_rx_month = rf_tx_month WHERE device_id = 2", "V-16 device_traffic.rf_rx_month"),
    ("full", "DELETE FROM migration_cohort", "V-16 migration_cohort"),
    ("full", "UPDATE traffic_samples SET last_tx = last_tx + 1", "V-16 traffic_samples.last_tx"),
    ("full", "UPDATE rf_samples SET last_dn = last_dn + 1", "V-16 rf_samples.last_dn"),
    ("full", "UPDATE traffic_samples SET public_key = ''", "V-17 traffic_samples.public_key"),
    ("gateways", "UPDATE gateways SET link_port = link_port + 1 WHERE id = 1", "V-18 gateways.link_port"),
    ("gateways", "UPDATE gateways SET created_at = '2020-01-01T00:00:00+03:00' WHERE id = 1", "V-18 gateways.created_at"),
    ("full", "INSERT INTO peer_iface VALUES ('awg1', 'moving', '10.9.1', 'x')", "V-18 peer_iface"),
    ("full", "UPDATE sqlite_sequence SET seq = 1 WHERE name = 'clients_histories'", "V-18 sqlite_sequence.clients_histories"),
    ("full", "UPDATE routing_device SET is_on = 0", "V-19 routing_device.is_on"),
    ("gateways", "DELETE FROM routing_grant", "V-19 routing_grant"),
    ("full", "INSERT INTO st_mail VALUES ('email_login', 'DUMMY', '2026-12-20T04:00:00+03:00')", "V-25 st_mail: лишний ключ"),
    ("full", "UPDATE st_backups SET updated_at = '2026-12-20T04:00:01+03:00'", "V-25 st_backups.updated_at"),
    ("gateways", "UPDATE st_slots SET value = replace(value, 'true', '1') WHERE key = 'gwlink_line_1'", "V-21 gwlink_line_<N>"),
    ("gateways", "UPDATE st_slots SET value = replace(value, '+03:00', '.000+03:00') WHERE key = 'gwlink_seen_1'", "V-21 gwlink_seen_<N>"),
    ("full", "INSERT INTO action_log (at, actor, op, target, outcome) VALUES ('1', '1', '1', '1', '1')", "V-30 action_log"),
    ("gateway_host", "INSERT INTO participants VALUES (2, '', 'x')", "V-26 participants"),
    ("gateway_host", "DELETE FROM participant_roles", "V-26 participant_roles"),
    ("gateway_host", "INSERT INTO st_mail VALUES ('email_login', 'DUMMY', '1')", "V-25 st_mail"),
    ("gateway_host", "DELETE FROM st_gw_keep WHERE key = 'synced'", "V-27 gw_keep_synced"),
]


def spoil(out, sql: str) -> None:
    con = sqlite3.connect(out / "root" / DB[1:])
    con.executescript(sql)
    con.close()


@pytest.mark.parametrize("name, sql, want", SPOILT, ids=[f"{n}-{w}" for n, _s, w in SPOILT])
def test_a_spoilt_base_is_named_by_its_point(made, name, sql, want):
    h, out = made(name)
    spoil(out, sql)
    got = said(h, out)
    assert want in got and "DUMMY" not in "".join(got)


@pytest.mark.parametrize("of, name", [(test_keys, "gateways"), (test_gateway, "gateway_host")])
def test_every_key_is_compared(made, of, name):
    """Каждый записанный ключ: испорчен — назван своей формой, пропал — тоже."""
    h, out = made(name, keys={**samples(of), "routing_active_gateway": "1", "gwlink_role": "active", "gwst_hi_lan": "1"})
    new = out / "root" / DB[1:]
    con = sqlite3.connect(new)
    tables = [t for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'st\\_%' ESCAPE '\\'")]
    places = [(t, k) for t in tables for (k,) in con.execute(f"SELECT key FROM {t}")]
    con.execute("PRAGMA journal_mode = DELETE")
    con.close()
    assert len(places) > 20
    kept = new.read_bytes()
    for change in ("UPDATE {0} SET value = '\"DUMMY\"' WHERE key = '{1}'", "DELETE FROM {0} WHERE key = '{1}'"):
        for table, key in places:
            spoil(out, change.format(table, key))
            got = [d for d in whole._sides(at(h), out) if d.point in (20, 21, 22, 27)]
            assert len(got) == 1 and "DUMMY" not in str(got), (table, key)
            new.write_bytes(kept)


@pytest.mark.parametrize("name, path, text, want", [
    ("users", "core/core.env", "AWG_CORE_ROLE=gateway\nAWG_CORE_AWG_DIR=/etc/amnezia/amneziawg\n", "V-29 core/core.env"),
    ("users", "core/bot.env", "BOT_TOKEN=DUMMY\n", "V-28 core/bot.env"),
    ("gateway_host", "core/bot.env", "BOT_TOKEN=DUMMY\n", "V-28 core/bot.env"),
    ("users", "agent/secrets.env", "", "V-28 /etc/awg-bot/agent/secrets.env"),
    ("users", "agent/limits.yaml", "DUMMY: [\n", "V-29 agent/limits.yaml"),
    ("users", "agent/limits.yaml", "odd: DUMMY\n", "V-29 limits.odd"),
])
def test_a_spoilt_file_is_named(made, name, path, text, want):
    h, out = made(name)
    (out / "root/etc/awg-bot" / path).write_text(text)
    got = said(h, out)
    assert want in got and "DUMMY" not in "".join(got)


def test_a_crooked_value_left_behind_is_named(made):
    """Негодное значение, которое терять нельзя: сборка на нём отказала бы, и молчать о нём сверка не вправе."""
    h, out = made("gateways", keys={"gwlink_seen_1": ISO})
    con = sqlite3.connect(out / "was.db")
    with con:
        con.execute("INSERT OR REPLACE INTO server_state (key, value) VALUES ('backup_event_due', 'DUMMY')")
    con.close()
    assert "V-21 backup_event_due" in said(h, out)


def test_the_product_is_asked_in_its_strict_mode(made, tmp_path):
    h, out = made("users")
    work = tmp_path / "work"
    for keys, error in (({"st_mail": ("odd_name",)}, "UnownedKeyError"), ({"st_mail": ("last_backup",)}, "ForeignKeyError"),
                        ({"st_mail": ("email_login",)}, "LookupError")):
        work.mkdir()
        with pytest.raises(Exception) as e:
            whole.target.opens(out / "root" / DB[1:], out / "root/etc/awg-bot", work, "server", keys)
        assert type(e.value).__name__ == error
        shutil.rmtree(work)


def test_own_lists_of_a_gateway_are_compared_by_bytes(made):
    h, out = made("gateway_host", prepare=lambda h: h.put("/etc/dnsmasq.d/awg-gw-vpn-user.conf", "# свой\n"))
    assert said(h, out) == []
    (out / "root/etc/awg-gw/dns/conf.d/awg-gw-vpn-user.conf").write_text("# чужой\n")
    assert said(h, out) == ["V-27 awg-gw-vpn-user.conf"]


def test_own_lists_of_a_gateway_with_transit_off_stay_where_they_are(made):
    h, out = made("gateway_host", prepare=lambda h: h.put("/var/lib/awg-gw/restore/awg-gw-vpn-user.conf", "# свой\n"))
    assert said(h, out) == []
    assert not (out / "root/etc/awg-gw").exists() and "restore" not in (out / "owners").read_text() + (out / "report.txt").read_text()


LINK = "# Линк до ВПС под условную маршрутизацию\n[Interface]\nPrivateKey = DUMMY\n[Peer]\nPublicKey = DUMMY\nAllowedIPs = 10.8.1.0/24\n"


@pytest.mark.parametrize("name, path", [("gateways", "/root/gw-{}.conf"), ("gateway_host", "/etc/amnezia/amneziawg/awglink.conf")])
def test_a_link_is_read_by_the_product_with_the_same_lines(made, ask, name, path):
    """С пояснениями 4.2.0 служба хоста 5.0.0 не прочла бы ключей канала, и шлюз не вышел бы на связь."""
    def lay(h):
        if name == "gateways":
            paths.extend(path.format(r[0]) for r in ask(h.db, "SELECT link_if FROM gateways ORDER BY id"))
        else:
            paths.append(path)
        for one in paths:
            h.put(one, LINK)
    paths: list[str] = []
    h, out = made(name, prepare=lay)
    assert paths and said(h, out) == []
    owners = (out / "owners").read_text()
    assert all(f"root 0600 {one}\n" in owners and (out / f"root{one}").read_text() == LINK.partition("\n")[2] for one in paths)
    staged = out / f"root{paths[0]}"
    for bad in (LINK, LINK.partition("\n")[2].replace("10.8.1.0", "10.9.1.0"), LINK.partition("\n")[2] + "Odd = 1\n"):
        staged.write_text(bad)
        assert said(h, out) == [f"V-32 {paths[0]}"]


def test_a_link_the_product_would_not_read_stops_the_move(made, ask):
    """Чужая строка, дописанная человеком: сказать до переключения, а не потерять шлюз после него."""
    paths: list[str] = []

    def lay(h):
        paths.extend(f"/root/gw-{r[0]}.conf" for r in ask(h.db, "SELECT link_if FROM gateways"))
        h.put(paths[0], LINK.partition("\n")[2].replace("[Peer]", "PostUp = true\n[Peer]"))
    h, out = made("gateways", prepare=lay)
    assert said(h, out) == [f"V-32 {paths[0]}"]


GOOD = {"hash": "ab" * 32, "domains": "a", "nets": "", "fetched_at": ISO}
FEED_KEYS = {"gwlink_lan_feeds_at": "1793881876", "gwlink_lan_feeds_checked": "1793881876"}


@pytest.mark.parametrize("text", ["{", "[]", json.dumps({**GOOD, "hash": "ab"}), json.dumps({**GOOD, "nets": None}),
                                  json.dumps({**GOOD, "fetched_at": "DUMMY"}), json.dumps({"hash": "ab" * 32})])
def test_crooked_feeds_are_not_expected(made, text):
    h, out = made("gateways", keys=FEED_KEYS, prepare=lambda h: h.put("/var/lib/awg-bot/lan-feeds.json", text))
    assert said(h, out) == []


def test_lost_feeds_are_named(made, monkeypatch):
    """Фиды годные, а сборка их не положила — вместе с ключами о них: чего нет в выходе, сверка знает от прежней установки."""
    monkeypatch.setattr(build.files, "feeds", lambda *_args: None)
    h, out = made("gateways", keys=FEED_KEYS, prepare=lambda h: h.put("/var/lib/awg-bot/lan-feeds.json", json.dumps(GOOD)))
    assert said(h, out) == ["V-20 gwlink_lan_feeds_at", "V-21 gwlink_lan_feeds_checked", "V-29 /var/lib/awg-bot/lan-feeds.json"]


def test_a_setting_of_another_kind_is_not_the_same(made):
    h, out = made("users")
    file = next(p for p in sorted((out / "root/etc/awg-bot/agent").glob("*.yaml")) if ": true\n" in p.read_text())
    file.write_text(file.read_text().replace(": true\n", ": 1\n", 1))
    assert [d[:5] for d in said(h, out)] == ["V-29 "]


def test_a_wrong_owner_is_named(made):
    h, out = made("users")
    (out / "owners").write_text((out / "owners").read_text().replace("root 0600 /etc/awg-bot/core/bot.env", "agent 0644 /etc/awg-bot/core/bot.env"))
    assert said(h, out) == ["V-28 /etc/awg-bot/core/bot.env"]


def test_a_base_the_product_does_not_open_is_named_without_its_words(made, monkeypatch):
    h, out = made("users")

    def broken(*_args: object) -> None:
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(whole.target, "opens", broken)
    assert said(h, out) == ["V-31 RuntimeError"] and not (out / "try").exists()


@pytest.mark.parametrize("name", ["users", "gateway_host"])
def test_opening_leaves_the_built_base_alone(made, name):
    h, out = made(name)
    new = out / "root" / DB[1:]
    was = new.read_bytes()
    assert said(h, out) == [] and new.read_bytes() == was
    assert [p.name for p in new.parent.iterdir() if p.name.startswith("bot.db")] == ["bot.db"]


# ── сама сверка ─────────────────────────────────────────────────────────────

def test_the_tables_of_forms_agree_with_the_rules():
    slots = {f for f in FORMS if f.startswith(("routing_gw_<N>_", "rt_src_"))}
    assert state.SERVER.keys() == server.RULES.keys() and not state.SERVER.keys() & (server.LEFT | slots)
    assert state.GATEWAY.keys() == gateway.RULES.keys() and not state.GATEWAY.keys() & gateway.LEFT
    for mine, rules in ((state.SERVER, server.RULES), (state.GATEWAY, gateway.RULES)):
        assert {f: (x.table, x.to) for f, x in mine.items()} == {f: (r.table, r.to) for f, r in rules.items()}


def test_the_check_takes_nothing_from_the_rules():
    for path in (REPO / "awgbot/upgrade42/verify").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                assert "rules" not in (node.module or "") and not {"rules", "move"} & {a.name for a in node.names}, path.name


def test_the_command_says_the_points_only(made, capsys):
    h, out = made("users")
    ask = ["--root", str(h.root), "verify", "--out", str(out)]
    assert entry.main(ask) == 0 and capsys.readouterr().out == ""
    spoil(out, "UPDATE clients SET name = 'DUMMY', device_limit = 77 WHERE id = 3")
    assert entry.main(ask) == entry.REFUSED
    assert capsys.readouterr().out == "REFUSE=verify\nWHAT=V-4 clients.device_limit\nWHAT=V-4 clients.name\nHIDDEN=0\nMORE=0\n"
    (out / "done").unlink()
    assert entry.main(ask) == entry.REFUSED and capsys.readouterr().out.startswith("REFUSE=read\n")


@pytest.mark.parametrize("name", ["users", "gateway_host"])
def test_on_places_the_files_are_those_checked(made, tmp_path, monkeypatch, capsys, name):
    _h, out = made(name)
    now = tmp_path / "now"
    shutil.copytree(out / "root", now)
    ask = ["--root", str(now), "verify", "--out", str(out), "--placed"]
    assert entry.main(ask) == entry.REFUSED and "WHAT=V-28 " in capsys.readouterr().out, "владелец не тот"
    me = pwd.getpwuid(os.getuid()).pw_name
    assert me not in ("root", "awg-agent")
    monkeypatch.setattr(whole, "_whose", lambda st: ("", ""))
    monkeypatch.setattr(whole, "_USERS", {"agent": "", "root": ""})
    assert placed(now, out) == ()
    left = [f"{DB}-journal", f"{DB}-shm", f"{DB}-wal", "/etc/awg-bot/agent/secrets.env", "/etc/awg-bot/bot/display.yaml", "/etc/awg-bot/conf",
            *(["/etc/awg-bot/core/bot.env"] if name == "gateway_host" else []), "/etc/awg-bot/env"]
    for path in left:
        (now / path[1:]).parent.mkdir(exist_ok=True)
        (now / path[1:]).touch()
    assert [d.what for d in placed(now, out)] == left
    for path in left:
        (now / path[1:]).unlink()
    (now / "etc/awg-bot/core/core.env").chmod(0o644)
    (now / DB[1:]).write_bytes(b"x")
    assert [str(d) for d in placed(now, out)] == [f"V-1 {DB}", "V-28 /etc/awg-bot/core/core.env"]


def test_an_owner_is_named_by_accounts():
    st = os.stat(__file__)
    assert whole._whose(st) == (pwd.getpwuid(st.st_uid).pw_name, grp.getgrgid(st.st_gid).gr_name)
