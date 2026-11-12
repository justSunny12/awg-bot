"""Ядро агента: DDL таблиц идентичности и служб ядра.

Цена ошибки: `executescript` или свой коммит в `ensure_*` — шаг перехода
оставляет базу между номерами схемы; повторный `ensure_*`, который что-то
меняет, — второй старт ломает схему; потерянный внешний ключ — привязки и роли
удалённого участника остаются жить и дают доступ; потерянное ограничение —
роль или вид кода, которых код не знает; два живых кода на один профиль —
перевыпуск не отзывает прежний.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent.kernel import tables
from awgbot.agent.kernel.db import Kernel

pytestmark = pytest.mark.unit

NOW = "2026-11-05T14:05:00+03:00"

IDENTITY_NAMES = ("participants", "participant_roles", "identities", "identities_participant", "api_keys", "claims",
                  "claims_target")
SERVICE_NAMES = ("action_log", "action_log_at", "action_log_actor", "kernel_idem", "kernel_idem_expires",
                 "ev_outbox", "ev_outbox_state", "ev_outbox_dedup")


@pytest.fixture
def kernel(tmp_path):
    k = Kernel(tmp_path / "k.db", busy_timeout_ms=50)
    yield k
    k.close()


@pytest.fixture
def con(kernel):
    with kernel.tx(immediate=True):
        tables.ensure_identity(kernel.conn())
        tables.ensure_services(kernel.conn())
    return kernel.conn()


def _schema(con) -> list[tuple[str, str, str]]:
    return [tuple(r) for r in con.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY name")]


def _columns(con, table: str) -> list[str]:
    return [r["name"] for r in con.execute(f"PRAGMA table_info({table})")]


def _person(con, name: str = "") -> int:
    return int(con.execute("INSERT INTO participants (name, created_at) VALUES (?, ?)", (name, NOW)).lastrowid)


# ── создание ─────────────────────────────────────────────────────────────────

def test_each_group_creates_its_tables_and_says_what_it_made(kernel):
    with kernel.tx(immediate=True):
        assert tables.ensure_identity(kernel.conn()) == IDENTITY_NAMES
        assert tables.ensure_services(kernel.conn()) == SERVICE_NAMES
    names = {name for _, name, _ in _schema(kernel.conn())}
    assert names == set(IDENTITY_NAMES) | set(SERVICE_NAMES)


def test_the_tables_have_the_columns_of_the_design(con):
    assert _columns(con, "participants") == ["id", "name", "created_at"]
    assert _columns(con, "participant_roles") == ["participant_id", "role"]
    assert _columns(con, "identities") == ["id", "participant_id", "provider", "subject", "label", "handle",
                                           "seen_at", "created_at"]
    assert _columns(con, "api_keys") == ["id", "participant_id", "sha256", "created_at", "last_used_at", "revoked_at"]
    assert _columns(con, "claims") == ["code_sha256", "purpose", "target_id", "mode", "expires_at", "created_by",
                                       "created_at"]
    assert _columns(con, "action_log") == ["id", "at", "actor", "op", "target", "outcome", "req"]
    assert _columns(con, "kernel_idem") == ["scope", "key", "print", "state", "boot", "outcome", "at", "expires"]


def test_a_second_ensure_changes_nothing(kernel, con):
    before = _schema(con)
    version = con.execute("PRAGMA schema_version").fetchone()[0]
    with kernel.tx(immediate=True):
        assert tables.ensure_identity(con) == ()
        assert tables.ensure_services(con) == ()
    assert _schema(con) == before
    assert con.execute("PRAGMA schema_version").fetchone()[0] == version, "повторный ensure трогал схему"


def test_ensure_adds_only_what_is_missing(kernel):
    con = kernel.conn()
    with kernel.tx(immediate=True):
        con.execute(tables.PARTICIPANTS.strip())
        _person(con, "прежний")
        made = tables.ensure_identity(con)
    assert made == IDENTITY_NAMES[1:]
    assert con.execute("SELECT name FROM participants").fetchone()[0] == "прежний"


def test_ensure_stays_inside_the_callers_transaction(kernel):
    """Шаг перехода создаёт таблицы в одной транзакции с подъёмом номера схемы:
    откат шага обязан унести и их."""
    con = kernel.conn()
    with pytest.raises(RuntimeError, match="шаг упал"):
        with kernel.tx(immediate=True):
            tables.ensure_identity(con)
            tables.ensure_services(con)
            assert con.in_transaction, "ensure закрыл транзакцию вызывающего"
            raise RuntimeError("шаг упал")
    assert _schema(con) == []


def test_every_statement_names_one_table_or_index():
    names = [tables.name_of(s) for s in (*tables.IDENTITY, *tables.SERVICES)]
    assert names == [*IDENTITY_NAMES, *SERVICE_NAMES]
    assert all("IF NOT EXISTS" not in s.upper() for s in (*tables.IDENTITY, *tables.SERVICES))
    with pytest.raises(ValueError):
        tables.name_of("DROP TABLE participants")


# ── идентичность: внешние ключи и ограничения ────────────────────────────────

def test_removing_a_participant_removes_his_roles_and_identities(con):
    keep, gone = _person(con), _person(con)
    for who in (keep, gone):
        con.execute("INSERT INTO participant_roles VALUES (?, 'admin')", (who,))
        con.execute("INSERT INTO identities (participant_id, provider, subject, created_at) VALUES (?, 'cli', ?, ?)",
                    (who, f"u{who}", NOW))
    con.execute("DELETE FROM participants WHERE id = ?", (gone,))
    assert [r[0] for r in con.execute("SELECT participant_id FROM participant_roles")] == [keep]
    assert [r[0] for r in con.execute("SELECT participant_id FROM identities")] == [keep]


@pytest.mark.parametrize("sql", [
    "INSERT INTO participant_roles VALUES (999, 'admin')",
    "INSERT INTO identities (participant_id, provider, subject, created_at) VALUES (999, 'cli', 'root', 'x')",
])
def test_a_role_or_identity_needs_a_living_participant(con, sql):
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        con.execute(sql)


def test_only_roles_without_a_profile_are_stored(con):
    who = _person(con)
    con.execute("INSERT INTO participant_roles VALUES (?, 'admin')", (who,))
    con.execute("INSERT INTO participant_roles VALUES (?, 'peer_admin')", (who,))
    for role in ("user", "holder", "stranger", ""):
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            con.execute("INSERT INTO participant_roles VALUES (?, ?)", (who, role))
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        con.execute("INSERT INTO participant_roles VALUES (?, 'admin')", (who,))


def test_an_identity_belongs_to_one_participant(con):
    first, second = _person(con), _person(con)
    put = "INSERT INTO identities (participant_id, provider, subject, created_at) VALUES (?, ?, ?, ?)"
    con.execute(put, (first, "telegram", "123", NOW))
    con.execute(put, (first, "cli", "123", NOW))                  # тот же предмет у другого поставщика — другая привязка
    con.execute(put, (second, "anything", "x", NOW))              # перечень поставщиков — в коде, не в схеме
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        con.execute(put, (second, "telegram", "123", NOW))
    row = con.execute("SELECT label, handle, seen_at FROM identities WHERE provider = 'telegram'").fetchone()
    assert tuple(row) == ("", "", None)


def test_a_claim_has_a_known_purpose(con):
    put = "INSERT INTO claims (code_sha256, purpose, target_id, created_by, created_at) VALUES (?, ?, ?, ?, ?)"
    for i, purpose in enumerate(("profile", "holder", "admin")):
        con.execute(put, (f"h{i}", purpose, None, "cli:root", NOW))
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        con.execute(put, ("h9", "friend", None, "cli:root", NOW))
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        con.execute(put, ("h0", "admin", None, "cli:root", NOW))
    assert con.execute("SELECT expires_at FROM claims WHERE code_sha256 = 'h0'").fetchone()[0] is None


def test_one_living_code_per_profile_or_device(con):
    put = "INSERT INTO claims (code_sha256, purpose, target_id, created_by, created_at) VALUES (?, ?, ?, ?, ?)"
    con.execute(put, ("a", "profile", 12, "telegram:1", NOW))
    con.execute(put, ("b", "holder", 12, "telegram:1", NOW))       # устройство 12 — не профиль 12
    con.execute(put, ("c", "profile", 13, "telegram:1", NOW))
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        con.execute(put, ("d", "profile", 12, "telegram:1", NOW))
    con.execute(put, ("e", "admin", None, "cli:root", NOW))        # без цели — сколько угодно
    con.execute(put, ("f", "admin", None, "cli:root", NOW))
    # перевыпуск заменяет: прежний код уходит, новый встаёт на то же место
    con.execute("DELETE FROM claims WHERE purpose = 'profile' AND target_id = 12")
    con.execute(put, ("d", "profile", 12, "telegram:1", NOW))


def test_an_api_key_is_known_by_its_id(con):
    con.execute("INSERT INTO participants (id, created_at) VALUES (1, ?)", (NOW,))
    put = "INSERT INTO api_keys (id, participant_id, sha256, created_at) VALUES (?, 1, ?, ?)"
    con.execute(put, ("k7f2aa01", "h", NOW))
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        con.execute(put, ("k7f2aa01", "h2", NOW))
    with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
        con.execute("INSERT INTO api_keys (id, participant_id, created_at) VALUES ('k7f2aa02', 1, ?)", (NOW,))
    with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
        con.execute("INSERT INTO api_keys (id, sha256, created_at) VALUES ('k7f2aa03', 'h', ?)", (NOW,))


def test_the_keys_of_a_participant_leave_with_it(con):
    """Ключ помнит участника сам: отозванный ключ без привязки уходит вместе с участником."""
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("INSERT INTO participants (id, created_at) VALUES (1, ?)", (NOW,))
    con.execute("INSERT INTO api_keys (id, participant_id, sha256, created_at, revoked_at) "
                "VALUES ('k7f2aa01', 1, 'h', ?, ?)", (NOW, NOW))
    con.execute("DELETE FROM participants WHERE id = 1")
    assert con.execute("SELECT COUNT(*) FROM api_keys").fetchone()[0] == 0


# ── службы ядра ──────────────────────────────────────────────────────────────

def test_an_action_line_defaults_target_and_request(con):
    con.execute("INSERT INTO action_log (at, actor, op, outcome) VALUES (?, 'cli:root', 'devices.add', 'ok')", (NOW,))
    row = con.execute("SELECT id, target, req FROM action_log").fetchone()
    assert tuple(row) == (1, "", "")
    with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
        con.execute("INSERT INTO action_log (at, actor, op) VALUES (?, 'cli:root', 'devices.add')", (NOW,))


def test_action_line_numbers_are_never_reused(con):
    """AUTOINCREMENT: «самые старые» — это наименьшие номера, и после уборки
    новая строка не получает номер убранной."""
    put = "INSERT INTO action_log (at, actor, op, outcome) VALUES (?, 'cli:root', 'x.y', 'ok')"
    for _ in range(3):
        con.execute(put, (NOW,))
    con.execute("DELETE FROM action_log")
    con.execute(put, (NOW,))
    assert con.execute("SELECT id FROM action_log").fetchone()[0] == 4


def test_an_idem_record_runs_without_an_outcome_and_is_done_with_one(con):
    put = ("INSERT INTO kernel_idem (scope, key, print, state, boot, outcome, at, expires) "
           "VALUES ('bot', ?, 'p', ?, 'b', ?, 1, 2)")
    con.execute(put, ("k1", "run", None))
    con.execute(put, ("k2", "done", '{"result":1}'))
    for key, state, outcome in (("k3", "run", "{}"), ("k4", "done", None), ("k5", "maybe", None)):
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            con.execute(put, (key, state, outcome))
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE|PRIMARY"):
        con.execute(put, ("k1", "run", None))
    con.execute("INSERT INTO kernel_idem (scope, key, print, state, boot, outcome, at, expires) "
                "VALUES ('cli', 'k1', 'p', 'run', 'b', NULL, 1, 2)")       # другая область — другой ключ
