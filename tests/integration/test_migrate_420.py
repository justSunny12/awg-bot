"""Шаг 1 схемы на установках 4.2.0: состояние из общей таблицы — по таблицам владельцев.

Что проверяется на каждом наборе `tests/fixtures/db420/` и на схеме живого хоста
(`live_schema_{main,gateway}.sql` с ключами `live_state_keys.txt`):
- схема после шага равна схеме свежей базы текущего кода (нормальная форма:
  столбцы, ключи, уникальности и условия таблицы множеством — как их видит сам
  SQLite, индексы дословно);
- каждая строка прежней общей таблицы учтена: лежит в таблице своего владельца
  с тем же значением и больше нигде, снятая — удалена и названа в журнале;
  счётчики шага сходятся с числом строк набора;
- остальные таблицы шаг не трогает (кроме журнала данных резерва — он сброшен, и
  таблиц, из которых уходят столбцы идентичности: их переносит и сверяет
  `test_migrate_420_identity.py`);
- повтор на базе своей схемы ничего не меняет;
- ключ без владельца — отказ с его именем, база остаётся как была;
- шаги исполняет только старт службы: `init_schema`, инструменты и гостевой
  экземпляр на базе прежней схемы отказывают словами причины; база новее кода —
  отказ; чужой файл прежней раскладки (реплика, снимок) отвергается до чтения.

Цена ошибки: потерянная или положенная не туда строка состояния живой
установки — молча другой сервер (забытые слоты, сброшенная пара, фраза копий);
шаг, оставивший базу между схемами, — служба не стартует, и откат кода её уже
не читает.
"""
from __future__ import annotations

import ast
import gzip
import hashlib
import json
import logging
import re
import sqlite3
from pathlib import Path

import pytest

from awgbot.agent.kernel import migrate, state, tables
from awgbot.agent.kernel.errors import SchemaAheadError, SchemaBehindError, StepUnownedError
from awgbot.agent.kernel.steps import s001, s002
from awgbot.infra.db import Database
from awgbot.proto import owners
from tests import statekeys

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "db420"
SETS = sorted(p.parent.name for p in FIX.glob("*/manifest.json"))
JOURNAL = set(s001.JOURNAL)
# таблицы, из которых шаг снимает столбцы идентичности (и снятая таблица передачи устройств)
IDENTITY_MOVED = {"clients", "reserve_peer", "clients_histories", "device_friend_histories", "device_friend"}


# ── помощники ───────────────────────────────────────────────────────────────

def _dump_text(name: str) -> str:
    d = FIX / name
    if (d / "base.sql.gz").exists():
        return gzip.decompress((d / "base.sql.gz").read_bytes()).decode("utf-8")
    return (d / "base.sql").read_text(encoding="utf-8")


def _restore(name: str, path: Path) -> Path:
    con = sqlite3.connect(str(path))
    try:
        con.executescript(_dump_text(name))
        con.commit()
    finally:
        con.close()
    return path


def _former_rows(path: Path) -> dict[str, str]:
    con = sqlite3.connect(str(path))
    try:
        return dict(con.execute(f"SELECT key, value FROM {s001.FORMER}"))
    finally:
        con.close()


def _text(sql: str) -> str:
    text = " ".join(re.sub(r"--[^\n]*", "", sql).split()).replace('"', "")
    return re.sub(r"\s*([(),])\s*", r"\1", text)


def _schema(con: sqlite3.Connection) -> set[tuple]:
    """Нормальная форма схемы. Таблица — множеством того, что о ней знает сам
    SQLite: столбцы (имя, тип, NOT NULL, умолчание, место в ключе), внешние ключи,
    уникальности, условия CHECK дословно. Порядок столбцов и то, записано ли
    ограничение у столбца или отдельной строкой, у баз, переживших несколько
    версий, свои — данные от этого не зависят. Индексы — текстом."""
    out: set[tuple] = set()
    for kind, name, sql in con.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' AND sql IS NOT NULL").fetchall():
        if kind != "table":
            out.add((kind, _text(sql)))
            continue
        cols = frozenset((r[1], str(r[2]).upper(), r[3], r[4], r[5]) for r in con.execute(f'PRAGMA table_info("{name}")'))
        fks = frozenset((r[3], r[2], r[4], r[5], r[6]) for r in con.execute(f'PRAGMA foreign_key_list("{name}")'))
        uniq = frozenset(
            (r[3], tuple(c[2] for c in con.execute(f'PRAGMA index_info("{r[1]}")')))
            for r in con.execute(f'PRAGMA index_list("{name}")') if r[3] in ("u", "pk"))
        checks = tuple(sorted(re.findall(r"CHECK\((?:[^()]|\([^()]*\))*\)", _text(sql))))
        auto = "AUTOINCREMENT" in sql.upper()
        out.add(("table", name, cols, fks, uniq, checks, auto, "WITHOUT ROWID" in sql.upper()))
    return out


@pytest.fixture(scope="module")
def fresh_schema(tmp_path_factory) -> set[tuple]:
    db = Database(str(tmp_path_factory.mktemp("fresh") / "bot.db"))
    try:
        db.init_schema()
        return _schema(db._connection())
    finally:
        db.close()


def _content(path: Path, skip: set[str]) -> dict[str, str]:
    """Таблица → отпечаток её строк (по именам столбцов, в порядке первичного ключа)."""
    con = sqlite3.connect(str(path))
    try:
        out = {}
        for (table,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"):
            if table in skip:
                continue
            cols = sorted(r[1] for r in con.execute(f'PRAGMA table_info("{table}")'))
            names = ", ".join(f'"{c}"' for c in cols)
            digest = hashlib.sha256()
            for row in con.execute(f'SELECT {names} FROM "{table}" ORDER BY {names}'):
                digest.update(repr(row).encode())
            out[table] = digest.hexdigest()
        return out
    finally:
        con.close()


def _menus(path: Path) -> list[dict]:
    """Строки меню чатов прежней базы — видом файла переноса."""
    con = sqlite3.connect(str(path))
    try:
        return [{"chat_id": c, "nav_message_id": n, "content_msg_ids": ids} for c, n, ids in con.execute(
            "SELECT chat_id, nav_message_id, content_msg_ids FROM ui_state ORDER BY chat_id")]
    finally:
        con.close()


def _state_rows(con: sqlite3.Connection) -> dict[str, tuple[str, str]]:
    """Ключ → (таблица, значение) по всем таблицам состояния; ключ в двух таблицах — провал."""
    out: dict[str, tuple[str, str]] = {}
    for st in state.tables():
        for key, value in con.execute(f"SELECT key, value FROM {st.name}"):
            assert key not in out, f"{key} лежит в {out[key][0]} и в {st.name}"
            out[key] = (st.name, value)
    return out


def _migrated(path: Path) -> tuple[Database, migrate.Report]:
    db = Database(str(path))
    try:
        report = db.migrate_schema()
        db.init_schema()
    except BaseException:
        db.close()
        raise
    return db, report


def _transfer(db: Database) -> dict:
    """Файл переноса следов интерфейса рядом с базой (его пишет шаг 2); нет — пусто."""
    path = Path(db.path).with_name("ui-4.2.json")
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"ui_state": [], "state": {}}


def _check_laid_out(db: Database, was: dict[str, str], report: migrate.Report) -> None:
    reg = owners.load()
    con = db._connection()
    now = _state_rows(con)
    retired = [k for k in was if reg.find_state(k).retired]
    # следы интерфейса шаг 1 кладёт по таблице владельца, а шаг 2 выписывает в файл переноса
    # хранилища бота с тем же значением и из базы удаляет
    moved = {k for k in was if k.startswith(s002.KEYS) and k not in retired}
    carried = _transfer(db)["state"]
    for key, value in was.items():
        rec = reg.find_state(key)
        if rec.retired:
            assert key not in now, f"снятый ключ {key} остался в {now[key][0]}"
        elif key in moved:
            assert key not in now, f"след интерфейса {key} остался в {now[key][0]}"
            assert carried.get(key) == value, f"{key}: в файле переноса не прежнее значение"
        else:
            assert now.get(key) == (rec.table, value), f"{key}: ждали {rec.table} с прежним значением, нашли {now.get(key)}"
            assert db.get_state(key) == value, f"{key}: продукт читает не то значение"
    assert set(carried) == moved, sorted(set(carried) ^ moved)
    # db_line база получает и сама — здесь она уже была; других ключей шаг и старт не добавляют
    assert set(now) == set(was) - set(retired) - moved, sorted(set(now) ^ (set(was) - set(retired) - moved))
    tally = report.steps[0].counts[s001.FORMER]
    assert (tally.before, dict(tally.accounted)) == (
        len(was), {s001.PLACED: len(was) - len(retired), s001.RETIRED: len(retired)})
    assert s001.FORMER not in {r[0] for r in con.execute("SELECT name FROM sqlite_master")}
    assert migrate.user_version(con) == len(migrate.STEPS)
    assert all(r[0] for r in con.execute("SELECT updated_at FROM st_kernel")), "строка состояния без времени записи"


# ── наборы 4.2.0 ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", SETS)
def test_the_step_lays_every_state_row_out_and_leaves_the_rest(name, tmp_path, fresh_schema):
    path = _restore(name, tmp_path / "bot.db")
    manifest = json.loads((FIX / name / "manifest.json").read_text(encoding="utf-8"))
    was = _former_rows(path)
    assert len(was) == manifest["server_state"]["count"] and sorted(was) == manifest["server_state"]["keys"]
    menus = _menus(path)
    before = _content(path, JOURNAL | IDENTITY_MOVED | {s001.FORMER, s002.TABLE})
    db, report = _migrated(path)
    try:
        assert (report.before, report.after, report.fresh) == (0, len(migrate.STEPS), False)
        assert _schema(db._connection()) == fresh_schema, f"{name}: схема после шага не равна свежей"
        _check_laid_out(db, was, report)
        # журнал данных резерва сброшен, как при восстановлении из копии: строка эпохи — заново, держателем
        con = db._connection()
        assert [tuple(r) for r in con.execute("SELECT id, role, applying FROM jrn_meta")] == [(1, "holder", 0)]
        for table in JOURNAL - {"jrn_meta"}:
            assert con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        # строки меню чатов — в файле переноса хранилища бота дословно, в базе их нет
        assert con.execute(f"SELECT COUNT(*) FROM {s002.TABLE}").fetchone()[0] == 0
        assert _transfer(db)["ui_state"] == menus
    finally:
        db.close()
    new_tables = state.table_names() | {tables.name_of(s) for s in (*tables.IDENTITY, *tables.SERVICES)}
    after = _content(path, JOURNAL | IDENTITY_MOVED | new_tables | {s002.TABLE})
    assert after == before, f"{name}: шаг тронул таблицы: {sorted(t for t in before if after.get(t) != before[t])}"


@pytest.mark.parametrize("name", ["users", "pair_two_admins", "gateway_host"])
def test_a_second_start_changes_nothing(name, tmp_path):
    path = _restore(name, tmp_path / "bot.db")
    db, _report = _migrated(path)
    db.close()
    before = _content(path, set())
    db, report = _migrated(path)
    try:
        assert (report.before, report.after, report.steps) == (len(migrate.STEPS), len(migrate.STEPS), ())
    finally:
        db.close()
    assert _content(path, set()) == before


@pytest.mark.parametrize("name", ["clean", "gateways"])
def test_a_key_without_an_owner_fails_the_step_and_leaves_the_base_as_it_was(name, tmp_path, caplog):
    path = _restore(name, tmp_path / "bot.db")
    con = sqlite3.connect(str(path))
    con.execute(f"INSERT INTO {s001.FORMER} (key, value) VALUES ('zz_nobody_knows', '1'), ('zz_other_3', '')")
    con.commit()
    con.close()
    Database(str(path)).close()                              # соединение продукта ставит режим журнала — до снимка байтов
    bytes_before = path.read_bytes()
    before = _content(path, set())
    db = Database(str(path))
    try:
        with caplog.at_level(logging.ERROR, logger="awgbot.kernel"), pytest.raises(StepUnownedError) as e:
            db.migrate_schema()
        assert e.value.keys == ("zz_nobody_knows", "zz_other_3") and e.value.why == "state_unowned"
        assert "zz_nobody_knows" in str(e.value) and "zz_other_3" in str(e.value)
        assert any("zz_nobody_knows" in r.getMessage() for r in caplog.records), "имени ключа нет в журнале"
        con = db._connection()
        assert migrate.user_version(con) == 0 and not con.in_transaction
        assert not state.laid_out(con) and con.execute(f"SELECT COUNT(*) FROM {s001.FORMER}").fetchone()[0]
        with pytest.raises(SchemaBehindError):
            db.init_schema()
    finally:
        db.close()
    assert _content(path, set()) == before
    assert path.read_bytes() == bytes_before, "отказавший шаг изменил файл базы"


def test_retired_keys_are_dropped_counted_and_named_in_the_log(tmp_path, caplog):
    path = _restore("gateways", tmp_path / "bot.db")
    retired = [f.replace("N", "2").replace("*", "0a1b") for f in owners.load().state_forms(retired=True)]
    con = sqlite3.connect(str(path))
    con.executemany(f"INSERT INTO {s001.FORMER} (key, value) VALUES (?, 'x')", [(k,) for k in retired])
    con.commit()
    con.close()
    was = _former_rows(path)
    with caplog.at_level(logging.INFO, logger="awgbot.kernel"):
        db, report = _migrated(path)
    try:
        _check_laid_out(db, was, report)
        assert report.steps[0].counts[s001.FORMER].accounted[s001.RETIRED] == len(retired) > 0
        line = next(r.getMessage() for r in caplog.records if "сняты ключи" in r.getMessage())
        assert all(k in line for k in retired), line
    finally:
        db.close()


def test_an_empty_value_is_carried_as_a_value(tmp_path):
    path = _restore("clean", tmp_path / "bot.db")
    con = sqlite3.connect(str(path))
    con.execute(f"INSERT INTO {s001.FORMER} (key, value) VALUES ('rsv_tail_keys', '')")
    con.commit()
    con.close()
    db, _report = _migrated(path)
    try:
        assert db.get_state("rsv_tail_keys") == "" and db.get_state("rsv_tail") is None
    finally:
        db.close()


# ── схема живого хоста ──────────────────────────────────────────────────────

def _live_keys(role: str) -> list[str]:
    out = []
    for line in (ROOT / "tests" / "fixtures" / "live_state_keys.txt").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#") and (f"({role})" in line or "(обе)" in line):
            out.append(statekeys.live_key(line.split()[0]))
    return out


@pytest.mark.parametrize("role", ["main", "gateway"])
def test_the_step_on_the_schema_of_a_live_host_with_every_live_key(role, tmp_path, fresh_schema):
    """База живого хоста пережила несколько версий: столбцы стоят в другом порядке."""
    path = tmp_path / "bot.db"
    keys = _live_keys(role)
    assert len(keys) > 30
    con = sqlite3.connect(str(path))
    con.executescript((FIX / f"live_schema_{role}.sql").read_text(encoding="utf-8"))
    con.executemany(f"INSERT INTO {s001.FORMER} (key, value) VALUES (?, ?)", [(k, f"значение {k}") for k in keys])
    con.commit()
    con.close()
    was = _former_rows(path)
    unowned = [k for k in was if owners.load().find_state(k) is None]
    assert not unowned, f"ключи живых хостов без владельца — шаг на таком хосте не пройдёт: {unowned}"
    db, report = _migrated(path)
    try:
        assert _schema(db._connection()) == fresh_schema, f"{role}: схема живого хоста после шага не равна свежей"
        _check_laid_out(db, was, report)
    finally:
        db.close()


# ── кто исполняет шаги ──────────────────────────────────────────────────────

def test_init_schema_refuses_a_base_of_the_former_schema_and_does_not_touch_it(tmp_path):
    path = _restore("users", tmp_path / "bot.db")
    before = _content(path, set())
    db = Database(str(path))
    try:
        with pytest.raises(SchemaBehindError) as e:
            db.init_schema()
        assert "база прежней схемы — сначала запусти сервис" in str(e.value) and e.value.why == "schema_behind"
    finally:
        db.close()
    assert _content(path, set()) == before and _former_rows(path)


def test_a_base_newer_than_the_code_is_refused_by_the_start_and_by_init_schema(tmp_path):
    db = Database(str(tmp_path / "bot.db"))
    try:
        db.init_schema()
        with db._tx() as cur:
            cur.execute(f"PRAGMA user_version = {len(migrate.STEPS) + 1}")
        for call in (db.migrate_schema, db.init_schema):
            with pytest.raises(SchemaAheadError) as e:
                call()
            assert "база новее кода — `awg-bot rollback` или обновление" in str(e.value)
    finally:
        db.close()


def test_a_fresh_base_gets_the_last_schema_number_and_no_former_table(tmp_path):
    db = Database(str(tmp_path / "bot.db"))
    try:
        report = db.migrate_schema()
        assert report.fresh and report.steps == ()
        db.init_schema()
        con = db._connection()
        assert migrate.user_version(con) == len(migrate.STEPS) and state.laid_out(con)
        assert s001.FORMER not in {r[0] for r in con.execute("SELECT name FROM sqlite_master")}
        assert db.migrate_schema().steps == ()
    finally:
        db.close()


def test_a_fresh_schema_is_created_whole_or_not_at_all(tmp_path, monkeypatch):
    """Оборванное создание не оставляет половину таблиц: следующий старт принял бы
    файл с `clients` и без номера схемы за живую базу прежней раскладки."""
    def boom(_con):
        raise RuntimeError("обрыв посреди создания")
    monkeypatch.setattr(tables, "ensure_services", boom)
    db = Database(str(tmp_path / "bot.db"))
    try:
        with pytest.raises(RuntimeError):
            db.init_schema()
        con = db._connection()
        assert migrate.shape(con) == "empty" and migrate.user_version(con) == 0
        monkeypatch.undo()
        db.init_schema()
        assert migrate.shape(con) == "live" and migrate.user_version(con) == len(migrate.STEPS)
    finally:
        db.close()


def test_the_schema_step_of_the_delivery_is_the_number_of_steps():
    beacon = (ROOT / "awgbot" / "core" / "compat.py").read_text(encoding="utf-8")
    assert re.findall(r"^SCHEMA_STEP *= *([0-9]+) *$", beacon, flags=re.M) == [str(len(migrate.STEPS))]
    assert [s.number for s in migrate.STEPS] == list(range(1, len(migrate.STEPS) + 1))


@pytest.mark.parametrize("entry, migrates", [("client", True), ("gateway", True), ("join", True), ("guest", False)])
def test_only_the_service_entries_run_the_steps_and_before_init_schema(entry, migrates):
    """Четыре входа службы: три исполняют шаги до `init_schema`; гостевой экземпляр
    не исполняет — его база собрана вторым сервером."""
    tree = ast.parse((ROOT / "awgbot" / "runtime" / "main" / f"{entry}.py").read_text(encoding="utf-8"))
    calls = sorted((n.lineno, n.func.attr) for n in ast.walk(tree) if isinstance(n, ast.Call)
                   and isinstance(n.func, ast.Attribute) and n.func.attr in ("migrate_schema", "init_schema"))
    names = [name for _line, name in calls]
    assert "init_schema" in names
    if migrates:
        assert names[:2] == ["migrate_schema", "init_schema"], names
    else:
        assert "migrate_schema" not in names, names


def test_nobody_but_the_service_entries_runs_the_steps():
    callers = []
    for path in statekeys.product_files():
        rel = path.relative_to(ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        if re.search(r"\bmigrate_schema\(|\bmigrate\.run\(|_migrate\.run\(", text):
            callers.append(rel)
    # и шаг над базой копии 4.x в её распакованном каталоге — не над рабочей базой
    assert sorted(callers) == ["awgbot/agent/backups/legacy42.py", "awgbot/infra/db/schema/mixin.py",
                               "awgbot/runtime/main/client.py", "awgbot/runtime/main/gateway.py",
                               "awgbot/runtime/main/gwnobot.py", "awgbot/runtime/main/join.py"], callers


def test_the_guest_refuses_a_replica_of_the_former_schema(tmp_path, monkeypatch, caplog):
    from awgbot.common import config
    from awgbot.runtime.main import guest
    path = _restore("clean", tmp_path / "bot.db")
    monkeypatch.setattr(config, "DB_PATH", path)
    with caplog.at_level(logging.CRITICAL), pytest.raises(SchemaBehindError):
        guest._open_replica()
    assert any(state.PEER_FORMER in r.getMessage() for r in caplog.records)
    assert _former_rows(path), "гость тронул реплику прежней схемы"


def test_the_terminal_tools_refuse_a_base_of_the_former_schema(tmp_path, monkeypatch, capsys):
    from awgbot.common import config
    from tools import gwssh, restore_backup, snapshot
    path = _restore("users", tmp_path / "bot.db")
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setattr(config, "ROLE", "client")
    assert snapshot.main(["--out", str(tmp_path / "out.enc")]) == 1
    assert state.OWN_FORMER in capsys.readouterr().err and not (tmp_path / "out.enc").exists()
    with pytest.raises(SystemExit) as e:
        gwssh._svc()
    assert state.OWN_FORMER in str(e.value)
    with pytest.raises(ValueError, match=state.OWN_FORMER):
        restore_backup._db_secret()
    assert _former_rows(path)


# ── чужие файлы прежней раскладки ───────────────────────────────────────────

def test_data_of_the_peer_in_the_former_layout_is_refused_before_any_key_is_read(tmp_path):
    from awgbot.agent.backups.merge import reserve as merge_reserve
    from awgbot.util import dbnames
    from awgbot.util.rsvjrn import opener
    from awgbot.util.rsvpkg import bot as pkgbot
    former = _restore("clean", tmp_path / "former.db")
    cur = Database(str(tmp_path / "cur.db"))
    cur.init_schema()
    cur.close()
    base = tmp_path / "base.db"
    base.write_bytes((tmp_path / "cur.db").read_bytes())
    for kw in ({"base_db": str(base), "rep_db": str(former)}, {"base_db": str(former), "rep_db": str(base)}):
        with pytest.raises(merge_reserve.MergeError, match=state.PEER_FORMER):
            merge_reserve.merge(dbnames, str(tmp_path / "cur.db"), **kw)
    with pytest.raises(sqlite3.DatabaseError, match=state.PEER_FORMER):
        opener.build(former, b"k" * 32, {"line": "x"}, tmp_path / "keep", tmp_path / "guest", button=False)
    with pytest.raises(pkgbot.BotPartError, match=state.OWN_FORMER):
        pkgbot.replica(str(former))
    with pytest.raises(pkgbot.BotPartError, match=state.OWN_FORMER):
        pkgbot.assert_clean(former.read_bytes())
    assert _former_rows(former)


@pytest.mark.parametrize("name", sorted(p.parent.parent.name for p in FIX.glob("*/backup/*.tgz.enc")))
def test_a_copy_taken_by_4_2_0_is_accepted_through_the_schema_step(name, monkeypatch):
    """Копию прежней раскладки правило приёма берёт: её база шагов схемы не проходила (заголовок
    `state/bot.db`), версия не ниже нижней границы копий — годится через шаг схемы. Из чата — своя
    по номеру администратора в её окружении (участников в базе 4.2.0 нет), чужая — отказ, а признак
    шага остаётся. Слова сторожа такую копию не отвергают: её база переводится шагом к
    восстановлению (tests/integration/test_backup_copy42.py)."""
    import io
    import tarfile

    from nacl import pwhash

    from awgbot.agent.backups import model as bm
    from awgbot.common import compat, config
    from awgbot.domain.backup import meta as backup_meta
    from awgbot.util import secrets_util
    monkeypatch.setattr(secrets_util, "_OPS", pwhash.argon2id.OPSLIMIT_MODERATE)     # копия снята боевыми параметрами
    monkeypatch.setattr(secrets_util, "_MEM", pwhash.argon2id.MEMLIMIT_MODERATE)
    phrase = re.search(r"Фраза шифрования копий: `([^`]+)`", (FIX / "README.md").read_text(encoding="utf-8")).group(1)
    blob = next((FIX / name / "backup").glob("*.tgz.enc")).read_bytes()
    with tarfile.open(fileobj=io.BytesIO(secrets_util.decrypt(blob, passphrase=phrase)), mode="r:gz") as tar:
        label = json.loads(tar.extractfile("state/backup-meta.json").read())
        base = tar.extractfile("state/bot.db").read()
        env = tar.extractfile("state/env").read()
    assert label["version"] == "4.2.0" and label["schema"] == 2 and compat.below_floor(label["version"])
    assert not compat.below_floor(label["version"], compat.BACKUP_FLOOR)
    got = backup_meta.accept(label, chat=False, db=base)
    assert got.ok and got.step1, got
    assert backup_meta.accept(label, chat=False).step1, "без базы под рукой — база 4.x по метке 2 ниже линии"
    admin = backup_meta.env_admin_id(env)
    monkeypatch.setattr(config, "ADMIN_ID", int(admin))
    own = backup_meta.accept(label, admin_id_copy=admin, chat=True, db=base)
    assert own.ok and own.step1, own
    monkeypatch.setattr(config, "ADMIN_ID", int(admin) + 1)
    other = backup_meta.accept(label, admin_id_copy=admin, chat=True, db=base)
    assert other.why == bm.OTHER_ADMIN and other.step1, other
    assert backup_meta.accept(label, admin_id_copy=admin, chat=False, db=base).ok, "из терминала — можно"
    assert backup_meta.check(label, chat=False, db=base) == ""


def test_kernel_service_tables_go_to_the_copy_and_the_replica_as_the_registry_says(services, db):
    """Журнал действий — в копию, но не в реплику; исходы действий — никуда: они о
    процессе этого хоста."""
    from awgbot.util.rsvpkg import bot as pkgbot
    with db._tx() as cur:
        cur.execute("INSERT INTO action_log (at, actor, op, outcome) "
                    "VALUES ('2026-11-01T10:00:00+03:00', 'cli:root', 'devices.add', 'ok')")
        cur.execute("INSERT INTO kernel_idem (scope, key, print, state, boot, outcome, at, expires) "
                    "VALUES ('cli', 'cli:root|k1', 'p', 'done', 'b', '{}', 1, 2)")

    def rows(raw: bytes | None) -> tuple[int, int]:
        path = Path(db.path).with_name("probe.db")
        path.write_bytes(raw if raw is not None else Path(db.path).read_bytes())
        con = sqlite3.connect(str(path))
        try:
            return (con.execute("SELECT COUNT(*) FROM action_log").fetchone()[0],
                    con.execute("SELECT COUNT(*) FROM kernel_idem").fetchone()[0])
        finally:
            con.close()
    assert rows(services.db_snapshot_bytes(db.path)) == (1, 0)
    assert rows(pkgbot.replica(db.path)) == (0, 0)
    con = db._connection()
    assert (con.execute("SELECT COUNT(*) FROM action_log").fetchone()[0],
            con.execute("SELECT COUNT(*) FROM kernel_idem").fetchone()[0]) == (1, 1), "чистка задела живую базу"
