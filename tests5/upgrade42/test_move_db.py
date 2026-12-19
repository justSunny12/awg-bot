"""Новая база: схема — продукта, строки — одной транзакцией, а при любом отказе файла нет.

Цена ошибки: наполовину записанная база, принятая за готовую, — потерянные люди; текст чужой ошибки в отчёте — закрытый
ключ устройства в журнале.
"""
from __future__ import annotations

import sqlite3
import stat

import pytest

from awgbot.agent.kernel import migrate
from awgbot.upgrade42.errors import MoveError, SourceError
from awgbot.upgrade42.move.db import NewBase
from awgbot.upgrade42.move.rows import Rows

PERSON = Rows("participants", ("id", "name", "created_at"), [(1, "", "t")])


@pytest.mark.parametrize("role, tables, absent", [
    ("server", {"clients", "devices", "gateways", "routing_slot", "identities", "action_log"}, set()),
    ("gateway", {"identities", "participants", "participant_roles", "claims", "action_log"}, {"clients", "devices", "gateways"}),
])
def test_the_base_has_the_tables_of_its_role_and_the_number_of_the_schema(tmp_path, ask, role, tables, absent):
    path = tmp_path / "agent.db"
    with NewBase(path, role):
        pass
    have = {r[0] for r in ask(path, "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert tables <= have and not absent & have
    assert ask(path, "PRAGMA user_version") == [(migrate.latest(),)]
    rows = {t: ask(path, f"SELECT COUNT(*) FROM {t}")[0][0] for t in have}
    assert {t for t, n in rows.items() if n} == {"st_kernel"}, "свежая схема не заводит ничего, кроме линии базы"


def test_the_finished_base_is_one_closed_file_for_root_only(tmp_path):
    path = tmp_path / "agent.db"
    with NewBase(path, "server") as new:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600, "права ставятся до первой строки"
        new.put(PERSON)
    assert [p.name for p in tmp_path.iterdir()] == ["agent.db"]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_nothing_is_seen_until_the_end(tmp_path, ask):
    path = tmp_path / "agent.db"
    with NewBase(path, "server") as new:
        new.put(PERSON)
        assert ask(path, "SELECT name FROM sqlite_master") == [], "схема и строки — одной транзакцией"
    assert ask(path, "SELECT id FROM participants") == [(1,)]


def _torn():
    yield (1, "", "t")
    raise SourceError("clients", "unreadable")


@pytest.mark.parametrize("bad, error", [
    (Rows("participants", ("id", "name", "created_at"), [(1, "secret-value", "t")] * 2), MoveError),
    (Rows("participants", ("id", "name", "created_at"), [(1, "", None)]), MoveError),
    (Rows("clients", ("id", "name", "created_at", "participant_id"), [(1, "secret-value", "t", 77)]), MoveError),
    (Rows("participants", ("id", "name", "created_at"), _torn()), SourceError),
], ids=["twice", "empty", "stranger", "source"])
def test_a_refused_row_leaves_no_file(tmp_path, bad, error):
    path = tmp_path / "agent.db"
    with pytest.raises(error) as e:
        with NewBase(path, "server") as new:
            new.put(bad)
    assert list(tmp_path.iterdir()) == []
    if error is MoveError:
        assert (e.value.what, e.value.why) == (bad.table, "refused") and e.value.code.startswith("SQLITE_CONSTRAINT")
        assert "secret" not in str(e.value) and e.value.__cause__ is None and e.value.__suppress_context__


def test_a_failed_commit_leaves_no_file(tmp_path):
    path = tmp_path / "agent.db"
    with pytest.raises(MoveError):
        with NewBase(path, "server") as new:
            new.put(PERSON)
            new._con.execute("PRAGMA defer_foreign_keys = ON")     # ссылка в никуда всплывает только в COMMIT
            new.put(Rows("identities", ("participant_id", "provider", "subject", "created_at"), [(9, "cli", "root", "t")]))
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("left", ["agent.db", "agent.db-journal", "agent.db-wal"])
def test_what_is_already_there_is_neither_used_nor_removed(tmp_path, left):
    (tmp_path / left).write_bytes(b"not ours")
    with pytest.raises(MoveError) as e:
        with NewBase(tmp_path / "agent.db", "server"):
            pass
    assert e.value.why == "exists"
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == {left: b"not ours"}


def test_a_missing_directory_is_a_refusal_not_a_crash(tmp_path):
    with pytest.raises(MoveError) as e:
        with NewBase(tmp_path / "no" / "agent.db", "server"):
            pass
    assert (e.value.why, e.value.code) == ("refused", "FileNotFoundError")


def test_a_broken_schema_leaves_no_file(tmp_path, monkeypatch):
    def broken(con: sqlite3.Connection, role: str) -> None:
        con.execute("CREATE TABLE a (b)")
        con.execute("CREATE TABLE a (b)")
    monkeypatch.setattr("awgbot.upgrade42.target.create", broken)
    with pytest.raises(MoveError):
        with NewBase(tmp_path / "agent.db", "server"):
            pass
    assert list(tmp_path.iterdir()) == []
