"""Прочие таблицы сервера: истории, ограничения, трафик, слоты, окно переезда, счётчики номеров.

Цена ошибки — тихая: суммы сходятся, а подсеть слота 3 досталась слоту 2, снятый номер устройства выдан новому и взял
его историю, выключенный доступ через шлюзы включился сам.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.upgrade42 import moment
from awgbot.upgrade42.catalog.tables import COLUMNS
from awgbot.upgrade42.errors import MoveError, SourceError
from awgbot.upgrade42.move.db import NewBase
from awgbot.upgrade42.rules.keys import Put
from awgbot.upgrade42.rules.net import Window
from awgbot.upgrade42.rules.people import Owner
from awgbot.upgrade42.rules.server import server
from awgbot.upgrade42.source.conf import Conf
from awgbot.upgrade42.source.db import Base
from awgbot.upgrade42.source.state import read

from .conftest import ADMIN, AT, SERVERS

SETS = (*SERVERS, "full")
# что 5.0.0 не хранит: колонка → почему
DROPPED = {
    "clients.tg_name_at": "момент сверки имени, а не обращения человека",
    "device_traffic.missing_count": "счёта пропаж пиров нет",
    "device_friend.friend_tg_id": "не использовалась и в 4.2.0",
    "device_friend_histories.friend_code": "текст кода в истории не хранится",
    "gateways.preferred": "предпочтительного слота нет",
    "devices.is_gateway": "считается по слотам: в 4.2.0 колонка пуста",
    "traffic_samples.last_update": "момента смены базы опроса нет: дельту считают по счётчикам",
    "rf_samples.last_update": "момента смены базы учёта через шлюзы нет",
}
NOT_HERE = {"ui_state", "reserve_peer", "reserve_traffic_monthly",
            "jrn_meta", "jrn_events", "jrn_tail", "jrn_counts", "jrn_seen"}
SAME = {
    "client_quota": (), "client_subscription": (), "client_grace": (), "client_pause": (), "rf_samples": ("last_update",),
    "traffic_monthly": (), "server_traffic_monthly": (), "client_quota_histories": (), "client_subscription_histories": (),
    "client_grace_histories": (), "client_pause_histories": (), "migration_cohort": (),
    "device_traffic": ("missing_count",), "devices_histories": ("block_reason", "traffic_limit"),
    "clients_histories": ("tg_id", "block_reason"), "device_friend_histories": ("friend_tg_id", "friend_code"),
}


def test_every_column_of_the_old_base_is_either_read_or_named_as_dropped(old420, move_all, monkeypatch):
    read: set[str] = set()
    plain = Base.rows

    def seen(self, table, columns):
        read.update(f"{table}.{c}" for c in columns)
        return plain(self, table, columns)
    monkeypatch.setattr(Base, "rows", seen)
    move_all(old420("full"))
    every = {f"{t}.{c}" for t, cols in COLUMNS.items() if t not in NOT_HERE for c in cols}
    assert every - read == set(DROPPED)
    assert {r.split(".")[0] for r in read} & NOT_HERE == set()


def test_the_full_set_has_rows_in_every_table(old420, ask):
    old = old420("full")
    empty = {t for t in COLUMNS if t not in NOT_HERE and ask(old, f"SELECT COUNT(*) FROM {t}") == [(0,)]}
    assert empty == {"gateways"}, "слоты проверяет набор gateways"


@pytest.mark.parametrize("name", SETS)
def test_rows_kept_as_they_are(old420, move_all, ask, name):
    old = old420(name)
    new = move_all(old)
    for table, without in SAME.items():
        columns = ", ".join(c for c in COLUMNS[table] if c not in without)
        sql = f"SELECT {columns} FROM {table} ORDER BY 1"
        assert ask(new, sql) == ask(old, sql), table


# ── истории ─────────────────────────────────────────────────────────────────

def test_whose_a_snapshot_was_is_said_by_the_account(old420, move_all, ask):
    new = move_all(old420("full"))
    assert ask(new, "SELECT id, who FROM clients_histories ORDER BY id") == [(4, "telegram:777000"), (6, None), (7, "telegram:777001")]
    assert ask(new, "SELECT id, who FROM device_friend_histories ORDER BY id") == [(3, "telegram:777002"), (5, None)]


def test_parts_of_a_snapshot_go_to_the_histories_of_their_owners(old420, move_all, ask):
    """Прежние строки — под своими номерами, новые — после последнего выданного, даже если та строка уже убрана."""
    new = move_all(old420("full"))
    assert ask(new, "SELECT * FROM client_block_histories ORDER BY id") \
        == [(2, 3, 16, "b-arch", "unblocked"), (10, 90, 5, "h-arch", "deleted")]
    assert ask(new, "SELECT device_id, client_id, reasons, archived_at, close_reason FROM device_block_histories") \
        == [(301, 90, 8, "d-arch", "deleted")]
    was = ask(old420("full"), "SELECT * FROM device_quota_histories ORDER BY id")
    assert [r[0] for r in was] == [1, 2]
    assert ask(new, "SELECT * FROM device_quota_histories ORDER BY id") \
        == [*was, (3, 301, 90, 5000, "d-arch", "deleted"), (4, 303, 91, 7000, "d-arch3", "upgraded")]


def test_no_code_text_is_left_in_the_new_base(old420, move_all):
    raw = move_all(old420("full")).read_bytes()
    assert b"FsecretCode" not in raw and b"CbWb4Pddeuic" not in raw


@pytest.mark.parametrize("name", SETS)
def test_no_number_is_given_out_twice(old420, edit, move_all, ask, name):
    old = old420(name)
    edit(old, "UPDATE sqlite_sequence SET seq = seq + 40", "INSERT INTO sqlite_sequence SELECT 'traffic_monthly', 500 "
              "WHERE NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'traffic_monthly')")
    new = move_all(old)
    had, has = dict(ask(old, "SELECT name, seq FROM sqlite_sequence")), dict(ask(new, "SELECT name, seq FROM sqlite_sequence"))
    kept = {t for t in had if t not in NOT_HERE}
    assert {"clients", "devices", "traffic_monthly"} <= kept
    assert {t for t in kept if has.get(t, 0) < had[t]} == set()
    assert {t for t in has if has[t] < (ask(new, f"SELECT max(id) FROM {t}")[0][0] or 0)} == set()
    assert ask(new, "SELECT COUNT(*), COUNT(DISTINCT name) FROM sqlite_sequence") == [(len(has), len(has))]


def test_a_counter_behind_its_own_rows_does_not_pull_the_numbers_back(old420, edit, move_all, ask):
    old = old420("users")
    edit(old, "UPDATE sqlite_sequence SET seq = 3 WHERE name = 'devices'")
    assert ask(move_all(old), "SELECT seq FROM sqlite_sequence WHERE name = 'devices'") == ask(old, "SELECT max(id) FROM devices")


# ── ограничения и трафик ────────────────────────────────────────────────────

@pytest.mark.parametrize("name", SETS)
def test_block_reasons_keep_their_bits_and_only_the_blocked_have_a_row(old420, move_all, ask, name):
    old = old420(name)
    new = move_all(old)
    for source, table in (("clients", "block_profile"), ("devices", "block_device")):
        want = ask(old, f"SELECT id, block_reason FROM {source} WHERE block_reason <> 0 ORDER BY id")
        assert ask(new, f"SELECT * FROM {table} ORDER BY 1") == want
        assert name not in ("users", "full") or len(want) >= 3


def test_a_sample_knows_the_key_it_was_taken_from(old420, move_all, ask):
    old = old420("full")
    want = ask(old, "SELECT t.device_id, last_rx, last_tx, d.public_key FROM traffic_samples t "
                    "JOIN devices d ON d.id = t.device_id ORDER BY 1")
    assert len(want) == 3
    assert ask(move_all(old), "SELECT device_id, last_rx, last_tx, public_key FROM traffic_samples ORDER BY 1") == want


def test_a_sample_of_a_lost_device_is_a_refusal(old420, edit, move_all, tmp_path):
    old = old420("full")
    edit(old, "INSERT INTO traffic_samples VALUES (9999, 1, 2, 't')")
    with pytest.raises(MoveError) as e:
        move_all(old)
    assert e.value.what == "traffic_samples" and not (tmp_path / "agent.db").exists()


# ── доступ через шлюзы, слоты, окно ─────────────────────────────────────────

@pytest.mark.parametrize("name", SETS)
def test_access_through_gateways_stays_where_it_was(old420, move_all, ask, name):
    old = old420(name)
    new = move_all(old)
    assert ask(new, "SELECT * FROM routing_grant ORDER BY 1") \
        == [(i, AT) for i, in ask(old, "SELECT id FROM clients WHERE routing_allowed = 1 ORDER BY id")]
    assert ask(new, "SELECT * FROM routing_device ORDER BY 1") == ask(old, "SELECT id, routing_on FROM devices ORDER BY id")
    sql = "SELECT COUNT(*), min(added_at), max(added_at), total({0}), min(domain), max(domain) FROM {1}"
    assert ask(new, sql.format("profile_id", "routing_domain")) == ask(old, sql.format("client_id", "client_routing_domains"))


def test_domains_stay_with_their_profiles(old420, move_all, ask):
    old = old420("full")
    want = ask(old, "SELECT client_id, domain, added_at FROM client_routing_domains ORDER BY 1, 2")
    assert want and ask(move_all(old), "SELECT profile_id, domain, added_at FROM routing_domain ORDER BY 1, 2") == want


def test_slots_keep_their_numbers_with_the_gap(old420, edit, move_all, ask):
    old = old420("gateways")
    sql = "SELECT id, device_id, link_if, link_port, link_cidr, lan_subnets, label, lan_mode, created_at FROM gateways ORDER BY id"
    edit(old, "UPDATE gateways SET id = 7, lan_subnets = '192.0.2.0/24', label = 'дача', lan_mode = 1 WHERE id = 1")
    was = ask(old, sql)
    assert [r[0] for r in was] == [2, 7]
    assert ask(move_all(old), sql) == was


@pytest.mark.parametrize("was, now", [
    ("2026-11-05T15:31:16+03:00", "2026-11-05T15:31:16+03:00"),
    ("2026-11-05T15:31:16.123456", "2026-11-05T15:31:16+03:00"),
    ("2026-11-05 12:31:16+00:00", "2026-11-05T15:31:16+03:00"),
])
def test_the_birth_of_a_slot_is_one_form_of_time(old420, edit, move_all, ask, was, now):
    old = old420("gateways")
    edit(old, f"UPDATE gateways SET created_at = '{was}' WHERE id = 2")
    assert ask(move_all(old), "SELECT created_at FROM gateways WHERE id = 2") == [(now,)]


def test_an_unreadable_birth_of_a_slot_is_a_refusal_with_its_number(old420, edit, move_all):
    old = old420("gateways")
    edit(old, "UPDATE gateways SET created_at = 'yesterday' WHERE id = 2")
    with pytest.raises(MoveError) as e:
        move_all(old)
    assert (e.value.what, e.value.code) == ("gateways.created_at", "slot 2") and "yesterday" not in str(e.value)


def test_the_storage_time_is_the_one_of_the_product():
    at = datetime(2026, 12, 20, 1, 2, 3, 999, tzinfo=timezone(timedelta(hours=5)))
    assert moment.STORE_TZ == STORE_TZ and moment.moment(at) == Clock().moment(at) == "2026-12-19T23:02:03+03:00"


@pytest.mark.parametrize("prefix", ["10.9.1", "10.9.1."])
def test_only_the_second_interface_gets_a_row(old420, move_all, ask, prefix):
    assert ask(move_all(old420("users"), Window("awg1", prefix)), "SELECT * FROM peer_iface") == [("awg1", "moving", "10.9.1", AT)]


def test_without_a_window_there_is_no_row(old420, move_all, ask):
    assert ask(move_all(old420("users")), "SELECT * FROM peer_iface") == []


@pytest.mark.parametrize("window", [Window("awg1", ""), Window("", "10.9.1")])
def test_half_a_window_is_a_refusal(old420, move_all, window):
    with pytest.raises(MoveError):
        move_all(old420("users"), window)


# ── база целиком ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", SETS)
def test_the_new_base_is_whole_and_has_nothing_unasked(old420, move_all, ask, name):
    new = move_all(old420(name))
    assert ask(new, "PRAGMA integrity_check") == [("ok",)] and ask(new, "PRAGMA foreign_key_check") == []
    tables = [r[0] for r in ask(new, "SELECT name FROM sqlite_master WHERE type = 'table'")]
    filled = {t for t in tables if ask(new, f"SELECT COUNT(*) FROM {t}")[0][0]}
    assert not filled & {"action_log", "kernel_idem", "ev_outbox"}


# ── отказ и работающий бот ──────────────────────────────────────────────────

def test_a_base_touched_while_it_was_read_leaves_no_new_one(old420, move_all, tmp_path, monkeypatch):
    old = old420("users")
    put, done = NewBase.put, []

    def touching(self, rows):
        put(self, rows)
        if not done:
            done.append(old.write_bytes(old.read_bytes() + b"x"))
    monkeypatch.setattr(NewBase, "put", touching)
    with pytest.raises(SourceError) as e:
        move_all(old)
    assert e.value.why == "changed" and not (tmp_path / "agent.db").exists()


def test_a_bot_that_still_writes_does_not_mix_two_moments(old420, move_all, ask, monkeypatch):
    """Строки читаются по ходу записи: правки бота между таблицами в новую базу не попадают."""
    old = old420("full")
    domains = ask(old, "SELECT client_id, domain, added_at FROM client_routing_domains ORDER BY 1, 2")
    bot = sqlite3.connect(old, isolation_level=None)
    bot.execute("PRAGMA journal_mode = WAL")
    bot.execute("UPDATE clients SET name = 'до' WHERE id = 3")
    put = NewBase.put

    def writing(self, rows):
        bot.execute("DELETE FROM client_routing_domains")
        bot.execute("UPDATE clients SET name = 'после' WHERE id = 3")
        put(self, rows)
    monkeypatch.setattr(NewBase, "put", writing)
    new = move_all(old)
    bot.close()
    assert domains and ask(new, "SELECT profile_id, domain, added_at FROM routing_domain ORDER BY 1, 2") == domains
    assert ask(new, "SELECT name FROM clients WHERE id = 3") == [("до",)]


def test_what_is_being_moved_does_not_show_its_values(old420, ask):
    old = old420("users")
    secrets = [r[0] for r in ask(old, "SELECT private_key FROM devices WHERE private_key IS NOT NULL")] + ["DUMMY db420 fixture phrase"]
    with Base(old) as base:
        shown = repr(server(base, read(base), Conf({}), Owner(ADMIN, "1"), Window("", ""), AT, False))
    assert "devices" in shown and not [s for s in secrets if s in shown]
    assert "phrase" not in repr(Put("t", "k", "a phrase"))
