"""Незаконченные ходы 4.2.0: каждая запись найдена и названа своей стадией, незнакомая стадия — не «кончился».

Цена ошибки: перенос посреди хода оставил бы шлюз на ключах, которых у сервера уже нет, а людей — у второго сервера.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from awgbot.upgrade42.errors import SourceError
from awgbot.upgrade42.source import interfaces, state, transactions
from awgbot.upgrade42.source.db import Base
from awgbot.upgrade42.source.files import Tree
from tests5.upgrade42.conftest import SETS, role_of

DATA, GW, AWG = transactions.DATA, transactions.GW, interfaces.CONF_DIR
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
                    for m in transactions.read(role_of(name), state.read(base), base, Tree(root), AWG)}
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
    ("clean", "fleet_target", '{"state": ""}', ("update", "done", "")),                     # так 4.2.0 закрывает ход
    ("clean", "fleet_target", '{"state": "DUMMY SECRET"}', ("update", "unknown", "")),      # не слово — не показывается
    *(("clean", "gwupd_2", json.dumps({"state": w}), ("slot_update", "active", w))
      for w in ("queued", "sent", "accepted", "reverting", "lost")),
    *(("clean", "gwupd_2", json.dumps({"state": w}), ("slot_update", "done", w))
      for w in ("done", "failed", "rolled_back", "refused", "reverted", "revert_failed")),
    ("clean", "gwupd_2", '{"state": "done", "hold": true}', ("slot_update", "active", "done")),
    ("clean", "gwupd_2", '{"state": "done", "pending": "upd_commit"}', ("slot_update", "active", "done")),
    ("clean", "gwupd_2", '{"state": "done", "hold": false, "pending": ""}', ("slot_update", "done", "done")),
    ("clean", "gwupd_2", "[1]", ("slot_update", "unknown", "")),
    ("clean", "gw_join_2", '{"id": "ab", "state": "waiting"}', ("join", "active", "waiting")),
    ("clean", "gw_join_2", '{"id": "ab", "state": "closing"}', ("join", "active", "closing")),
    ("clean", "gw_join_2", '{"id": "ab"}', ("join", "active", "")),
    ("clean", "gw_join_2", '{"id": "", "state": "waiting"}', ("join", "done", "waiting")),
    ("clean", "gw_join_2", "[]", ("join", "unknown", "")),
    ("clean", "gw_join_2", '{"id": "ab", "state": {"k": "DUMMY"}}', ("join", "active", "")),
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


@pytest.fixture
def lay(root):
    def put(path: str, body: str = "") -> None:
        at = root / path.lstrip("/")
        at.parent.mkdir(parents=True, exist_ok=True)
        at.write_text(body)
    return put


@pytest.mark.parametrize("name", ["update-guard", "update-hold"])
def test_a_mark_of_an_update_is_an_update_on_both_roles(found, lay, name):
    lay(f"{DATA}/{name}")
    for base in ("clean", "gateway_host"):
        assert found(base) == {("update", f"{DATA}/{name}"): ("active", "")}


@pytest.mark.parametrize("body, stage", [("77\n", "active"), ("77 x\n", "active"), ("78\n", "done"), ("", "done"),
                                         ("x", "done"), ("1\n", "done"), ("0\n", "done"), ("-77\n", "done")])
def test_a_running_mark_means_a_running_process(found, lay, root, body, stage):
    """4.2.0 оставляет файл после восстановления и после отказа: «идёт» — только живой процесс."""
    for pid in ("0", "1", "77"):
        (root / "proc" / pid).mkdir(parents=True)
    lay(f"{DATA}/update-running", body)
    for base in ("clean", "gateway_host"):
        assert found(base) == {("update", f"{DATA}/update-running"): (stage, "")}


@pytest.mark.parametrize("path", [
    f"{DATA}/.restore-prune", f"{DATA}/backups/restore-pending.tgz.enc", f"{DATA}/backups/restore-pending.plan.json",
    f"{DATA}/bot.db.restore-new", f"{DATA}/bot.db.restore-old", f"{DATA}/bot.db-wal.restore-old",
    "/etc/awg-bot/env.restore-old", "/etc/awg-bot/conf/app.yaml.restore-new", f"{AWG}/awg0.conf.restore-old",
    "/root/gw-home.conf.restore-new"])
def test_a_restore_that_was_not_finished_is_seen_wherever_it_replaced_files(found, lay, path):
    lay(path)
    assert found("clean") == {("restore", path): ("active", "")}
    assert found("gateway_host") == {}, "у шлюза копий нет"


def test_other_files_of_root_are_not_a_restore(found, lay):
    for path in ("/root/notes.restore-old", "/root/gw-home.conf", f"{DATA}/backups/a.tgz.enc", f"{AWG}/awg0.conf"):
        lay(path)
    assert found("clean") == {}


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
