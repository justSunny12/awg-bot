"""Шаг 1 схемы на установках 4.2.0: кто есть кто — из столбцов профилей в идентичность.

Что проверяется на каждом наборе `tests/fixtures/db420/` (администратор установки —
`ADMIN_ID` из `env` набора, как его даёт служба):
- у каждого профиля с аккаунтом Telegram — участник с той же привязкой, тем же
  именем, коротким именем и отметкой сверки, что были в столбцах профиля
  (сверка построчно со снимком до шага); привязок Telegram столько, сколько
  различных аккаунтов в наборе, плюс новые участники администратора и
  администратора второго сервера, если их аккаунта среди профилей нет;
- приглашение ждущего профиля и ожидающая передача устройства открываются
  прежним кодом; мёртвый код активного профиля не перенесён;
- роль `admin` и привязка терминала `cli:root` — у одного участника, того, чей
  аккаунт назван администратором; `peer_admin` — у участника с аккаунтом из
  строки пары (один администратор на оба сервера — тот же участник; свой —
  отдельный);
- остальное в профилях, строке пары и дочерних таблицах (устройства, подписки,
  квоты, трафик, списки адресов) — до и после одинаково; счётчик номеров
  профилей не уменьшился; внешние ключи сходятся; схема и порядок столбцов —
  как у свежей базы.

Сверх наборов, правкой восстановленной базы до шага: администратор второго
сервера — пользователь этого сервера; администратор установки не назван; код у
активного профиля; истории с аккаунтом и кодом; база живого хоста с иным
порядком столбцов и с данными; неизвестный схеме столбец; провал сверки.

Цена ошибки: потерянная привязка — человек больше не узнан своим ботом;
перенесённый не туда код — ссылка приглашения открывает чужой профиль или не
открывает ничего; вторая роль администратора — права у постороннего; шаг,
оставивший базу между схемами, — служба не стартует.
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from pathlib import Path

import pytest

from awgbot.agent.kernel import migrate, state, tables
from awgbot.agent.kernel.errors import StepFailedError
from awgbot.agent.kernel.steps import s001, s002
from awgbot.agent.kernel.steps.s001 import identity as s001_identity
from awgbot.agent.kernel.steps.s001 import rebuild as s001_rebuild
from awgbot.common import config
from awgbot.infra.db import Database
from tests import identkit
from tests.integration.test_migrate_420 import FIX, IDENTITY_MOVED, SETS, _content, _migrated, _restore

pytestmark = pytest.mark.integration

PAIR_SETS = ("pair_one_admin", "pair_two_admins")
# строки меню чатов уходят из базы в файл переноса хранилища бота шагом 2 (сверка — test_migrate_420)
SKIP = IDENTITY_MOVED | set(s001.JOURNAL) | {s001.FORMER, s002.TABLE}


# ── помощники ───────────────────────────────────────────────────────────────

def _env_admin(name: str) -> int:
    for line in (FIX / name / "env").read_text(encoding="utf-8").splitlines():
        if line.startswith("ADMIN_ID="):
            return int(line.split("=", 1)[1].strip() or 0)
    return 0


def _rows(path: Path, table: str) -> list[dict]:
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute(f'SELECT * FROM "{table}" ORDER BY rowid')]
    finally:
        con.close()


def _seq(path: Path, table: str) -> int:
    con = sqlite3.connect(str(path))
    try:
        row = con.execute("SELECT seq FROM sqlite_sequence WHERE name = ?", (table,)).fetchone()
        return int(row[0]) if row else 0
    finally:
        con.close()


def _sql(path: Path, *statements: tuple) -> None:
    con = sqlite3.connect(str(path))
    try:
        for statement in statements:
            con.execute(*statement)
        con.commit()
    finally:
        con.close()


def _without(rows: list[dict], drop) -> list[dict]:
    return [{k: v for k, v in r.items() if k not in drop} for r in rows]


def _order(con: sqlite3.Connection) -> dict[str, list[str]]:
    names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                       "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {t: [str(c[1]) for c in con.execute(f'PRAGMA table_info("{t}")')] for t in names}


@pytest.fixture(scope="module")
def fresh_order(tmp_path_factory) -> dict[str, list[str]]:
    db = Database(str(tmp_path_factory.mktemp("fresh") / "bot.db"))
    try:
        db.init_schema()
        return _order(db._connection())
    finally:
        db.close()


class Before:
    """Снимок базы 4.2.0 до шага — по именам столбцов, без SQL по ним."""

    def __init__(self, path: Path):
        self.clients = _rows(path, "clients")
        self.friends = _rows(path, "device_friend")
        self.peers = _rows(path, "reserve_peer")
        self.seq = _seq(path, "clients")
        self.content = _content(path, SKIP)
        self.tgs = {int(r["tg_id"]) for r in self.clients if r["tg_id"] is not None}


def _one(con, sql: str, args: tuple = ()):
    row = con.execute(sql, args).fetchone()
    return None if row is None else row[0]


def _owner(con, provider: str, subject: str):
    return _one(con, "SELECT participant_id FROM identities WHERE provider = ? AND subject = ?", (provider, subject))


def _holders(con, role: str) -> list[int]:
    return [int(r[0]) for r in con.execute("SELECT participant_id FROM participant_roles WHERE role = ? "
                                           "ORDER BY participant_id", (role,))]


def _check_people(db: Database, was: Before, admin: int, peer_admin: int) -> set[int]:
    """Каждый аккаунт — участник с прежними именами; возвращает новых участников (аккаунты)."""
    con = db._connection()
    extra = {a for a in (admin, peer_admin) if a and a not in was.tgs}
    subjects = sorted(str(r[0]) for r in con.execute("SELECT subject FROM identities WHERE provider = 'telegram'"))
    assert subjects == sorted(str(t) for t in was.tgs | extra)
    assert _one(con, "SELECT COUNT(*) FROM participants") == len(was.tgs | extra), "участников не по одному на аккаунт"
    for r in was.clients:
        pid = _one(con, "SELECT participant_id FROM clients WHERE id = ?", (r["id"],))
        if r["tg_id"] is None:
            assert pid is None, f"профиль {r['id']} без аккаунта получил участника"
            assert identkit.tg_of(db, r["id"]) is None
            continue
        assert pid == _owner(con, "telegram", str(r["tg_id"])), f"профиль {r['id']}: участник не его аккаунта"
        got = con.execute("SELECT label, handle, seen_at FROM identities WHERE participant_id = ? "
                          "AND provider = 'telegram'", (pid,)).fetchall()
        assert [tuple(g) for g in got] == [(r["tg_name"], r["tg_username"], r["tg_name_at"])], r["id"]
        client = db.get_client(r["id"])
        assert (client.tg_id, client.tg_name, client.tg_username, client.tg_name_at) == \
            (r["tg_id"], r["tg_name"], r["tg_username"], r["tg_name_at"]), f"профиль {r['id']} читается не так"
    return extra


def _check_codes(db: Database, was: Before) -> tuple[int, int]:
    """Живые коды открывают свои цели, мёртвые — ничего; возвращает (приглашений, передач)."""
    con = db._connection()
    invites = 0
    for r in was.clients:
        code = r["invite_code"]
        if code is None:
            assert not identkit.invite_live(db, r["id"])
            continue
        if r["activation_status"] == "pending":
            invites += 1
            assert db.get_client_by_invite(code).id == r["id"], f"код профиля {r['id']} не открывает его"
            assert identkit.invite_opens(db.path, code, r["id"])
        else:
            assert db.get_client_by_invite(code) is None, f"мёртвый код профиля {r['id']} ожил"
            assert not identkit.invite_live(db, r["id"])
    handed = 0
    for r in was.friends:
        if r["friend_code"] is None or r["friend_status"] != "pending":
            assert not identkit.handover_live(db, r["device_id"])
            continue
        handed += 1
        assert db.get_device_by_friend_code(r["friend_code"]).id == r["device_id"]
        assert identkit.handover_opens(db.path, r["friend_code"], r["device_id"])
        assert db.get_device(r["device_id"]).friend_status == "pending"
    assert _one(con, "SELECT COUNT(*) FROM claims WHERE purpose = 'profile'") == invites
    assert _one(con, "SELECT COUNT(*) FROM claims WHERE purpose = 'holder'") == handed
    assert _one(con, "SELECT COUNT(*) FROM claims") == invites + handed
    assert {r[0] for r in con.execute("SELECT created_by FROM claims")} <= {s001_identity.MIGRATE}
    sha = {r[0] for r in con.execute("SELECT code_sha256 FROM claims")}
    plain = {r["invite_code"] for r in was.clients} | {r["friend_code"] for r in was.friends}
    assert not sha & plain, "код лёг открытым текстом"
    assert sha <= {hashlib.sha256(str(c).encode()).hexdigest() for c in plain if c}
    return invites, handed


def _check_admin(db: Database, admin: int) -> None:
    con = db._connection()
    if not admin:
        assert _holders(con, "admin") == [] and _owner(con, "cli", "root") is None
        return
    pid = _owner(con, "telegram", str(admin))
    assert pid is not None and _holders(con, "admin") == [pid], "роль admin не у участника администратора"
    assert _owner(con, "cli", "root") == pid and _one(con, "SELECT COUNT(*) FROM identities WHERE provider = 'cli'") == 1


def _check_rest(db: Database, path: Path, was: Before, fresh_order: dict) -> None:
    con = db._connection()
    assert _without(_rows(path, "clients"), {"participant_id"}) == _without(was.clients, s001_rebuild.DROPPED["clients"])
    assert _without(_rows(path, "reserve_peer"), ()) == _without(was.peers, s001_rebuild.DROPPED["reserve_peer"])
    assert _seq(path, "clients") >= was.seq, "счётчик номеров профилей уменьшился"
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    assert _order(con) == fresh_order, "порядок столбцов после шага не как у свежей базы"


# ── наборы 4.2.0 ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", SETS)
def test_the_step_moves_who_is_who_and_keeps_the_rest(name, tmp_path, monkeypatch, fresh_order):
    path = _restore(name, tmp_path / "bot.db")
    manifest = json.loads((FIX / name / "manifest.json").read_text(encoding="utf-8"))
    admin = _env_admin(name)
    monkeypatch.setattr(config, "ADMIN_ID", admin)
    was = Before(path)
    assert len(was.tgs) == manifest["tg_ids"]
    assert sum(r["invite_code"] is not None for r in was.clients) == manifest["invites"]["profile"]
    assert sum(r["friend_code"] is not None for r in was.friends) == manifest["invites"]["device"]
    assert len(was.peers) == manifest["reserve_peer"]
    peer_admin = int(was.peers[0]["peer_admin_id"] or 0) if was.peers else 0
    db, report = _migrated(path)
    try:
        con = db._connection()
        extra = _check_people(db, was, admin, peer_admin)
        if admin and admin in extra:
            assert _one(con, "SELECT name FROM participants WHERE id = ?",
                        (_owner(con, "telegram", str(admin)),)) == s001_identity.ADMIN_NAME
        invites, handed = _check_codes(db, was)
        assert invites == sum(r["activation_status"] == "pending" and r["invite_code"] is not None for r in was.clients)
        assert invites <= manifest["profiles_pending"]
        _check_admin(db, admin)
        guests = [r for r in was.clients if r["kind"] == "guest"]
        assert len(guests) == manifest["holders"] and all(r["tg_id"] is not None for r in guests)
        assert _one(con, "SELECT COUNT(*) FROM devices WHERE holder_client_id IS NOT NULL") == manifest["held_devices"]
        if peer_admin:
            pid = _owner(con, "telegram", str(peer_admin))
            assert _holders(con, "peer_admin") == [pid] and db.reserve_peer_admin_id() == peer_admin
        else:
            assert _holders(con, "peer_admin") == []
        if name == "pair_one_admin":
            assert peer_admin == admin and _holders(con, "peer_admin") == _holders(con, "admin")
        if name == "pair_two_admins":
            assert peer_admin != admin and _holders(con, "peer_admin") != _holders(con, "admin")
            assert _one(con, "SELECT COUNT(*) FROM clients WHERE participant_id = ?",
                        (_holders(con, "peer_admin")[0],)) == 0, "администратор второго сервера получил профиль"
        counts = report.steps[0].counts
        with_tg = sum(r["tg_id"] is not None for r in was.clients)
        assert dict(counts["clients"].accounted) == {s001_identity.WITH: with_tg,
                                                     s001_identity.WITHOUT: len(was.clients) - with_tg}
        codes = sum(r["invite_code"] is not None for r in was.clients)
        assert (counts["clients.invite_code"].before, dict(counts["clients.invite_code"].accounted)) == \
            (codes, {s001_identity.TO_CLAIMS: invites, s001_identity.DEAD_CODE: codes - invites})
        assert dict(counts["device_friend"].accounted) == {s001_identity.TO_CLAIMS: handed,
                                                           s001_identity.NO_CODE: len(was.friends) - handed}
        _check_rest(db, path, was, fresh_order)
    finally:
        db.close()
    new = {tables.name_of(s) for s in (*tables.IDENTITY, *tables.SERVICES)}
    after = _content(path, SKIP | new | state.table_names())
    assert after == was.content, f"{name}: шаг тронул таблицы: {sorted(t for t in after if was.content.get(t) != after[t])}"


def test_the_admin_of_the_second_server_is_a_user_here(tmp_path, monkeypatch):
    path = _restore("pair_two_admins", tmp_path / "bot.db")
    monkeypatch.setattr(config, "ADMIN_ID", _env_admin("pair_two_admins"))
    was = Before(path)
    user = next(r for r in was.clients if r["tg_id"] is not None and int(r["tg_id"]) != config.ADMIN_ID)
    _sql(path, ("UPDATE reserve_peer SET peer_admin_id = ?", (user["tg_id"],)))
    db, report = _migrated(path)
    try:
        con = db._connection()
        pid = _one(con, "SELECT participant_id FROM clients WHERE id = ?", (user["id"],))
        assert _holders(con, "peer_admin") == [pid], "роль ушла не участнику его профиля"
        assert _one(con, "SELECT COUNT(*) FROM identities WHERE provider = 'telegram'") == len(was.tgs), \
            "для пользователя этого сервера заведён второй участник"
        assert db.reserve_peer_admin_id() == user["tg_id"]
        assert dict(report.steps[0].counts["reserve_peer"].accounted) == {
            s001_identity.ROLE_GIVEN: 1, s001_identity.ROLE_NEW: 0, s001_identity.NO_PEER_ADMIN: 0}
    finally:
        db.close()


def test_without_an_admin_in_the_environment_nobody_gets_the_role_and_the_log_says_so(tmp_path, monkeypatch, caplog):
    path = _restore("users", tmp_path / "bot.db")
    monkeypatch.setattr(config, "ADMIN_ID", 0)
    was = Before(path)
    with caplog.at_level(logging.WARNING, logger="awgbot.kernel"):
        db, _report = _migrated(path)
    try:
        con = db._connection()
        assert _holders(con, "admin") == [] and _owner(con, "cli", "root") is None
        assert _one(con, "SELECT COUNT(*) FROM identities WHERE provider = 'telegram'") == len(was.tgs)
        _check_codes(db, was)
    finally:
        db.close()
    assert any("администратора в окружении нет" in r.getMessage() and "sudo awg-bot admin code" in r.getMessage()
               for r in caplog.records), [r.getMessage() for r in caplog.records]


def test_a_code_left_on_an_active_profile_is_not_carried(tmp_path, monkeypatch):
    path = _restore("users", tmp_path / "bot.db")
    monkeypatch.setattr(config, "ADMIN_ID", _env_admin("users"))
    first = Before(path)
    active = next(r for r in first.clients if r["activation_status"] == "active" and r["invite_code"] is None
                  and not r["is_service"])
    _sql(path, ("UPDATE clients SET invite_code = 'DUMMYDEADCODE' WHERE id = ?", (active["id"],)))
    was = Before(path)
    db, report = _migrated(path)
    try:
        assert db.get_client_by_invite("DUMMYDEADCODE") is None and not identkit.invite_live(db, active["id"])
        invites, _handed = _check_codes(db, was)
        tally = report.steps[0].counts["clients.invite_code"]
        dead = sum(r["invite_code"] is not None and r["activation_status"] != "pending" for r in was.clients)
        assert dead >= 1 and dict(tally.accounted) == {s001_identity.TO_CLAIMS: invites, s001_identity.DEAD_CODE: dead}
    finally:
        db.close()


def test_histories_name_the_account_in_words_and_lose_the_code(tmp_path, monkeypatch):
    path = _restore("users", tmp_path / "bot.db")
    monkeypatch.setattr(config, "ADMIN_ID", _env_admin("users"))
    at = "2026-11-01T10:00:00+03:00"
    _sql(path,
         ("INSERT INTO clients_histories (client_id, tg_id, name, device_limit, block_reason, is_service, created_at, "
          "archived_at, close_reason) VALUES (901, 7001, 'Ушёл', 2, 0, 0, ?, ?, 'deleted')", (at, at)),
         ("INSERT INTO clients_histories (client_id, tg_id, name, device_limit, block_reason, is_service, created_at, "
          "archived_at, close_reason) VALUES (902, NULL, 'Не пришёл', 1, 0, 0, ?, ?, 'deleted')", (at, at)),
         ("INSERT INTO device_friend_histories (device_id, client_id, friend_tg_id, friend_code, friend_status, "
          "archived_at, close_reason) VALUES (77, 5, 7002, NULL, 'active', ?, 'revoked')", (at,)),
         ("INSERT INTO device_friend_histories (device_id, client_id, friend_tg_id, friend_code, friend_status, "
          "archived_at, close_reason) VALUES (78, 5, NULL, 'DUMMYOLDCODE', 'pending', ?, 'revoked')", (at,)))
    clients_was, friends_was = _rows(path, "clients_histories"), _rows(path, "device_friend_histories")
    db, report = _migrated(path)
    try:
        clients_now, friends_now = _rows(path, "clients_histories"), _rows(path, "device_friend_histories")
    finally:
        db.close()

    def who(tg):
        return None if tg is None else f"telegram:{tg}"
    assert clients_now == [{**{k: v for k, v in r.items() if k != "tg_id"}, "who": who(r["tg_id"])}
                           for r in clients_was]
    assert friends_now == [{**{k: v for k, v in r.items() if k not in ("friend_tg_id", "friend_code")},
                            "who": who(r["friend_tg_id"])} for r in friends_was]
    assert [r["who"] for r in clients_now] == ["telegram:7001", None]
    assert "friend_code" not in friends_now[0], "код остался в истории"
    counts = report.steps[0].counts
    assert counts["перестройка clients_histories"].accounted == {s001_rebuild.MOVED: 2}
    assert counts["перестройка device_friend_histories"].accounted == {s001_rebuild.MOVED: 2}


def test_numbers_of_deleted_profiles_are_not_given_again(tmp_path, monkeypatch):
    """Удалённые профили оставили счётчик номеров выше последнего живого: на их номера
    ссылаются истории, и перестроенная таблица новый профиль ими не назовёт."""
    path = _restore("users", tmp_path / "bot.db")
    monkeypatch.setattr(config, "ADMIN_ID", _env_admin("users"))
    _sql(path, ("UPDATE sqlite_sequence SET seq = seq + 50 WHERE name = 'clients'",))
    top = _seq(path, "clients")
    assert top > max(r["id"] for r in _rows(path, "clients"))
    db, _report = _migrated(path)
    try:
        assert _seq(path, "clients") == top
        at = "2026-11-01T10:00:00+03:00"
        cid = db.create_client("Новый", 1, at, at, "DUMMYNEWCODE")
        assert cid == top + 1, "номер удалённого профиля выдан заново"
        assert db.get_client_by_invite("DUMMYNEWCODE").id == cid
    finally:
        db.close()


# ── база живого хоста: иной порядок столбцов и данные ───────────────────────

def _live_base(role: str, source: str, path: Path) -> Path:
    """Схема живого хоста, в неё — строки набора по именам столбцов."""
    src = _restore(source, path.with_name("src.db"))
    con = sqlite3.connect(str(path))
    try:
        con.executescript((FIX / f"live_schema_{role}.sql").read_text(encoding="utf-8"))
        con.execute("ATTACH DATABASE ? AS src", (str(src),))
        live = [r[0] for r in con.execute("SELECT name FROM main.sqlite_master WHERE type = 'table' "
                                          "AND name NOT LIKE 'sqlite_%'")]
        theirs = {r[0] for r in con.execute("SELECT name FROM src.sqlite_master WHERE type = 'table'")}
        for table in live:
            if table not in theirs:
                continue
            cols = [str(c[1]) for c in con.execute(f'PRAGMA main.table_info("{table}")')]
            have = {str(c[1]) for c in con.execute(f'PRAGMA src.table_info("{table}")')}
            names = ", ".join(f'"{c}"' for c in cols if c in have)
            con.execute(f'INSERT INTO main."{table}" ({names}) SELECT {names} FROM src."{table}"')
        con.execute("DELETE FROM main.sqlite_sequence")
        con.execute("INSERT INTO main.sqlite_sequence SELECT * FROM src.sqlite_sequence")
        con.commit()
        con.execute("DETACH DATABASE src")
    finally:
        con.close()
    return path


@pytest.mark.parametrize("role, source", [("main", "users"), ("gateway", "gateway_host")])
def test_a_live_host_with_its_column_order_and_data_is_rebuilt_to_the_fresh_order(role, source, tmp_path, monkeypatch,
                                                                                 fresh_order):
    path = _live_base(role, source, tmp_path / "bot.db")
    monkeypatch.setattr(config, "ADMIN_ID", _env_admin(source))
    con = sqlite3.connect(str(path))
    try:
        live_order = _order(con)
    finally:
        con.close()
    differ = {t for t, cols in live_order.items() if t in fresh_order and cols != fresh_order[t]}
    assert differ - set(s001_rebuild.DROPPED), "схема живого хоста не отличается порядком — проверять нечего"
    rows_was = {t: _rows(path, t) for t in live_order if t in fresh_order and t not in SKIP}
    was = Before(path)
    db, report = _migrated(path)
    try:
        rebuilt = {k.split(" ", 1)[1] for k in report.steps[0].counts if k.startswith("перестройка ")}
        assert rebuilt == differ | (set(s001_rebuild.DROPPED) & set(live_order)), sorted(rebuilt ^ differ)
        for table in rebuilt:
            assert report.steps[0].counts[f"перестройка {table}"].accounted == {
                s001_rebuild.MOVED: report.steps[0].counts[f"перестройка {table}"].before}
        _check_people(db, was, config.ADMIN_ID, 0)
        _check_codes(db, was)
        _check_rest(db, path, was, fresh_order)
    finally:
        db.close()
    for table, rows in rows_was.items():
        assert sorted(map(repr, (sorted(r.items()) for r in _rows(path, table)))) == \
            sorted(map(repr, (sorted(r.items()) for r in rows))), f"{role}: строки {table} после перестройки другие"


# ── отказы: база остаётся как была ──────────────────────────────────────────

def _refused(path: Path, match: str) -> None:
    Database(str(path)).close()                              # соединение продукта ставит режим журнала — до снимка байтов
    before = path.read_bytes()
    db = Database(str(path))
    try:
        with pytest.raises(StepFailedError, match=match):
            db.migrate_schema()
        con = db._connection()
        assert migrate.user_version(con) == 0 and not con.in_transaction
        assert int(con.execute("PRAGMA foreign_keys").fetchone()[0]) == 1, "внешние ключи на соединении не включились"
    finally:
        db.close()
    assert path.read_bytes() == before, "отказавший шаг изменил файл базы"


def test_a_column_the_schema_does_not_know_fails_the_step_by_its_name(tmp_path, monkeypatch):
    path = _restore("users", tmp_path / "bot.db")
    monkeypatch.setattr(config, "ADMIN_ID", _env_admin("users"))
    _sql(path, ("ALTER TABLE devices ADD COLUMN zz_local_note TEXT",))
    _refused(path, "zz_local_note")


@pytest.mark.parametrize("plant, why", [
    ("INSERT INTO participant_roles (participant_id, role) VALUES (1, 'admin')", "участников с ролью admin 2"),
    ("INSERT INTO identities (participant_id, provider, subject, created_at) VALUES (1, 'telegram', '555000555', 'x')",
     "привязок Telegram"),
], ids=["second-admin", "extra-telegram"])
def test_a_reckoning_that_does_not_add_up_fails_the_step_and_leaves_the_base(plant, why, tmp_path, monkeypatch):
    """Таблицы идентичности уже есть (их создала оборванная попытка или чужая рука) и
    несут лишнее: сверка после переноса не сходится — шаг откатывается целиком."""
    path = _restore("users", tmp_path / "bot.db")
    monkeypatch.setattr(config, "ADMIN_ID", _env_admin("users"))
    con = sqlite3.connect(str(path))
    try:
        tables.ensure_identity(con)
        con.execute("INSERT INTO participants (id, name, created_at) VALUES (1, 'чужой', 'x')")
        con.execute(plant)
        con.commit()
    finally:
        con.close()
    _refused(path, why)
