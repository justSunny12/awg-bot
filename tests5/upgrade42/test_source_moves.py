"""Незаконченные ходы 4.2.0: каждая запись найдена и названа своей стадией, незнакомая стадия — не «кончился».

Цена ошибки: перенос посреди хода оставил бы шлюз на ключах, которых у сервера уже нет, а людей — у второго сервера.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from awgbot.upgrade42.errors import SourceError
from awgbot.upgrade42.source import state, transactions
from awgbot.upgrade42.source.db import Base
from awgbot.upgrade42.source.files import Tree
from tests5.upgrade42.conftest import SETS, role_of

DATA, GW = transactions.DATA, transactions.GW
PUT = "INSERT OR REPLACE INTO server_state (key, value) VALUES ('{}', '{}')"


@pytest.fixture
def root(tmp_path) -> Path:
    at = tmp_path / "root"
    for where in (DATA, GW):
        (at / where.lstrip("/")).mkdir(parents=True)
    return at


@pytest.fixture
def found(base420, edit, root):
    """Ходы базы набора после правок: {(код, где): (стадия, слово)}."""
    def run(name: str, *sql: str) -> dict[tuple[str, str], tuple[str, str]]:
        path = base420(name)
        edit(path, *sql)
        with Base(path) as base:
            return {(m.code, m.where): (m.stage, m.state)
                    for m in transactions.read(role_of(name), state.read(base), base, Tree(root))}
    return run


@pytest.mark.parametrize("name", [n for n in SETS if not n.startswith("pair_")])
def test_a_quiet_installation_has_no_open_move(found, name):
    assert {k: v for k, v in found(name).items() if v[0] != "done"} == {}


@pytest.mark.parametrize("name", ["pair_one_admin", "pair_two_admins"])
def test_a_pair_at_home_is_a_pair_and_not_a_move_of_people(found, name):
    got = found(name)
    assert got[("pair", "reserve_peer")] == ("active", "")
    assert all(stage == "done" for (code, _), (stage, _w) in got.items() if code == "moving")


@pytest.mark.parametrize("key, word, stage", [
    ("rsv_out", "leaving", "active"), ("rsv_out", "away", "active"), ("rsv_out", "returning", "active"),
    ("rsv_out", "home", "done"), ("rsv_out", "serving", "unknown"),
    ("rsv_in", "taking", "active"), ("rsv_in", "serving", "active"), ("rsv_in", "releasing", "active"),
    ("rsv_in", "idle", "done"), ("rsv_in", "relay", "done"), ("rsv_in", "away", "unknown"),
])
def test_people_on_the_way_are_seen_from_both_sides(found, key, word, stage):
    put = PUT.format(key, json.dumps({"state": word}))
    assert found("pair_two_admins", put)[("moving", key)] == (stage, word)
    assert ("moving", key) not in found("clean", put), "без пары хода нет: вести его некому"


def test_a_side_that_has_never_moved_is_at_home(found):
    got = found("pair_two_admins", PUT.format("rsv_out", '{"gen": 1}'), PUT.format("rsv_in", "[1"))
    assert got[("moving", "rsv_out")] == ("done", "home") and got[("moving", "rsv_in")] == ("unknown", "")


@pytest.mark.parametrize("name, key, value, want", [
    ("clean", "fleet_target", '{"state": "running"}', ("update", "active", "running")),
    ("clean", "fleet_target", '{"state": "rolling_back"}', ("update", "active", "rolling_back")),
    ("clean", "fleet_target", '{"state": "done"}', ("update", "done", "done")),
    ("clean", "fleet_target", '{"state": "rollback_failed"}', ("update", "done", "rollback_failed")),
    ("clean", "fleet_target", '{"state": "paused"}', ("update", "unknown", "paused")),
    ("clean", "fleet_target", '{"id": "x"}', ("update", "unknown", "")),
    ("clean", "gw_join_2", '{"id": "ab", "state": "waiting"}', ("join", "active", "waiting")),
    ("clean", "gw_join_2", '{"id": "ab", "state": "closing"}', ("join", "active", "closing")),
    ("clean", "gw_join_2", '{"id": "ab"}', ("join", "active", "")),
    ("clean", "gw_join_2", '{"id": "", "state": "waiting"}', ("join", "done", "waiting")),
    ("clean", "gw_join_2", "[]", ("join", "unknown", "")),
    ("clean", "gwlink_rekey_2", '{"state": "staged"}', ("rekey", "active", "staged")),
    ("clean", "gwlink_rekey_2", '{"state": "asked"}', ("rekey", "active", "asked")),
    ("clean", "gwlink_rekey_2", '{"state": "switched"}', ("rekey", "active", "switched")),
    ("clean", "gwlink_rekey_2", '{"state": "declined"}', ("rekey", "done", "declined")),
    ("clean", "gwlink_rekey_2", '{"state": ["staged"]}', ("rekey", "unknown", "")),
    ("clean", "gwlink_rekey_2", "{", ("rekey", "unknown", "")),
    ("clean", "gwlink_rekey_cancel_2", "ab12", ("rekey", "active", "")),
    ("clean", "migration_state", "running", ("generation", "active", "running")),
    ("clean", "migration_state", "paused", ("generation", "unknown", "paused")),
    ("gateway_host", "gw_upd", '{"state": "checking"}', ("update", "active", "checking")),
    ("gateway_host", "gw_upd", '{"state": "accepted"}', ("update", "active", "accepted")),
    ("gateway_host", "gw_upd", '{"state": "applying"}', ("update", "active", "applying")),
    ("gateway_host", "gw_upd", '{"state": "reverting"}', ("update", "active", "reverting")),
    ("gateway_host", "gw_upd", '{"state": "reverted"}', ("update", "done", "reverted")),
    ("gateway_host", "gw_upd", '{"state": "revert_failed"}', ("update", "done", "revert_failed")),
    ("gateway_host", "gw_upd", '{"state": "asked"}', ("update", "unknown", "asked")),
])
def test_a_record_of_a_move_is_named_by_its_stage(found, name, key, value, want):
    got = found(name, PUT.format(key, value))
    assert got == {(want[0], key): (want[1], want[2])}


@pytest.mark.parametrize("name, code", [
    ("update-running", "update"), ("update-guard", "update"), ("update-hold", "update"),
    (".restore-new", "restore"), (".restore-old", "restore"), ("restore-pending.tgz.enc", "restore"),
    ("restore-pending.plan.json", "restore"), (".restore-prune", "restore")])
def test_a_mark_in_the_data_directory_is_a_move(found, root, name, code):
    (root / DATA.lstrip("/") / name).write_text("")
    assert found("clean") == {(code, f"{DATA}/{name}"): ("active", "")}
    assert found("gateway_host") == ({(code, f"{DATA}/{name}"): ("active", "")} if code == "update" else {})


def test_finished_marks_are_not_moves(found, root):
    for name in ("update-ok", "update-rolled-back", "update-guard.lock", "restore-done.json"):
        (root / DATA.lstrip("/") / name).write_text("")
    assert found("clean") == {}


@pytest.mark.parametrize("name, body, want", [
    ("uplink.txn", "", ("uplink", "active", "")), ("link.next", "", ("cfgtxn", "active", "")),
    *(("link.txn", w, ("rekey", "active", w)) for w in ("asked", "ready", "switched", "back")),
    ("link.txn", "declined", ("rekey", "done", "declined")), ("link.txn", "staged", ("rekey", "unknown", "staged")),
    *(("join.json", w, ("join", "active", w)) for w in ("pairing", "accepted", "linked")),
    *(("join.json", w, ("join", "done", w)) for w in ("done", "refused")),
    ("join.json", "new", ("join", "unknown", "new")),
])
def test_a_file_of_a_gateway_move_is_named_by_its_stage(found, root, name, body, want):
    (root / GW.lstrip("/") / name).write_text(json.dumps({"state": body}) if body else "")
    assert found("gateway_host") == {(want[0], f"{GW}/{name}"): (want[1], want[2])}
    assert found("clean") == {}, "у сервера этих файлов нет"


def test_leftovers_beside_a_move_are_not_moves(found, root):
    for name in ("link.prev", "uplink.next", "rekey.next", "uplink.pending"):
        (root / GW.lstrip("/") / name).write_text("")
    assert found("gateway_host") == {}


@pytest.mark.parametrize("name", ["link.txn", "join.json"])
def test_a_file_that_cannot_be_read_is_not_no_move(found, root, name):
    (root / GW.lstrip("/") / name).write_text('{"state": "asked"')
    with pytest.raises(SourceError) as e:
        found("gateway_host")
    assert e.value.what == f"{GW}/{name}"
