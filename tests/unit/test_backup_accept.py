"""Правило приёма копии и метка схемы 3.

База копии — по заголовку `state/bot.db` (номер шага схемы и редакция), без него — по
полям метки 3; метка 2 без базы под рукой — база 4.x ниже линии совместимости, выше —
по версии, как прежде. Администратор копии из чата — номер окружения копии (как всегда)
или общая привязка Telegram администраторов копии и здешнего. Вырезка из снимка базы —
ровно по реестру владения. Слова исхода опознаются функцией слов, а не текстом.
"""
from __future__ import annotations

import io
import json
import logging
import sqlite3
import tarfile

import pytest

from awgbot.agent.backups import _accept
from awgbot.agent.backups import model as bm
from awgbot.agent.kernel import migrate, state, tables
from awgbot.common import compat
from awgbot.common import config as cfg
from awgbot.domain.backup import meta
from awgbot.infra.db import Database
from awgbot.proto import owners

pytestmark = pytest.mark.unit

PHRASE = "DUMMY-phrase-of-the-accept-rule"
STEP, REV = _accept.code_base()
NEW = "9.9.9"                                          # версия в линии совместимости при любом её значении
FORMER_KEYS = ("rsv_pkg_in", "rsv_guest_links", "rsv_jrn_in", "rsv_jrn_out", "rsv_quorum", "rsv_probes", "rsv_qkeys",
               "rsv_qlog", "rsv_rfpeer")
FORMER_TABLES = ("jrn_meta", "jrn_events", "jrn_tail", "jrn_counts", "jrn_seen", "jrn_moments", "kernel_idem", "ev_outbox")
# состояние хвоста журнала и его переноса — о строках jrn_tail и событиях jrn_events, которых в копии нет
TAIL_KEYS = ("rsv_tail", "rsv_tail_moved", "rsv_tail_keys")


class Calls:
    """Подставные источники правила со счётом обращений."""

    def __init__(self, *, gen: int = 1, here: str = "1", copy=None, here_admins=()) -> None:
        self.n: dict[str, int] = {}
        self._gen, self._here, self._copy, self._here_admins = gen, here, copy, tuple(here_admins)

    def _hit(self, name: str) -> None:
        self.n[name] = self.n.get(name, 0) + 1

    def gen(self) -> int:
        self._hit("gen")
        return self._gen

    def here(self) -> str:
        self._hit("here")
        return self._here

    def copy(self):
        self._hit("copy")
        return self._copy

    def here_admins(self):
        self._hit("here_admins")
        return self._here_admins


def decide(label, *, head=None, chat=False, env="", calls: Calls | None = None) -> _accept.Verdict:
    c = calls or Calls()
    return _accept.decide(label, db_head=head, generation=c.gen, chat=chat, env_admin=env, admin_here=c.here,
                          copy_admins=c.copy, here_admins=c.here_admins)


def label(schema=3, version=NEW, **kw) -> dict:
    out = {"schema": schema, "role": "main", "created_at": "2026-11-12T10:00:00+03:00", "version": version,
           "awg_gen": 1, "db_line": "", "gateways": []}
    if schema == 3:
        out.update({"db_step": STEP, "db_rev": REV})
    out.update(kw)
    return out


def base_bytes(tmp_path, name: str, *, admins=(), fresh: bool = True) -> bytes:
    """База копии: схема кода с администратором (первая привязка — роль) или голая база без шагов."""
    path = tmp_path / f"{name}.db"
    if fresh:
        db = Database(str(path))
        db.init_schema()
        for i, tg in enumerate(admins):
            if i == 0:
                db.admin_sync(int(tg))
            else:
                with db._tx():
                    db._ident.bind(db._ident.holder("admin"), "telegram", str(tg), "2026-11-12T10:00:00+03:00")
        db.close()
    else:
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE clients (id INTEGER PRIMARY KEY)")
        con.commit()
        con.close()
    from awgbot.domain.backup.archive import BackupArchiveMixin
    raw = BackupArchiveMixin.db_snapshot_bytes(path)
    assert raw is not None
    return raw


# ── заголовок базы и поля метки ──────────────────────────────────────────────

def test_the_head_is_read_from_the_file_without_opening_the_base(tmp_path):
    path = tmp_path / "h.db"
    con = sqlite3.connect(path)
    con.execute("PRAGMA user_version = 7")
    con.execute("PRAGMA application_id = 3")
    con.execute("CREATE TABLE t (v)")
    con.commit()
    con.close()
    assert _accept.head(path.read_bytes()) == (7, 3)
    assert _accept.head(None) is None and _accept.head(b"DUMMY") is None
    assert _accept.head(b"SQLite format 3\x00" + b"\0" * 10) is None, "обрезанный заголовок — не база"


def test_the_label_names_the_step_of_the_base_or_of_the_code(tmp_path):
    assert _accept.code_base() == (len(migrate.STEPS), migrate.STEPS[-1].rev)
    db = Database(str(tmp_path / "l.db"))
    db.init_schema()
    try:
        got = meta.build(db, "main")
    finally:
        db.close()
    assert (got["schema"], got["db_step"], got["db_rev"]) == (3, STEP, REV)
    got = meta.build(None, "main")
    assert (got["db_step"], got["db_rev"]) == (STEP, REV), "без базы — шаг кода"
    assert _accept.head(base_bytes(tmp_path, "snap")) == (STEP, REV)


def test_the_label_of_a_copy_is_schema_three_with_the_head_of_its_base(services, monkeypatch, tmp_path):
    monkeypatch.setattr(cfg, "ENV_PATH", None)
    monkeypatch.setattr(cfg, "CONF_DIR", tmp_path / "noconf")
    monkeypatch.setattr(cfg, "DB_PATH", services.db.path)
    with tarfile.open(fileobj=io.BytesIO(services.build_backup_archive()), mode="r:gz") as tar:
        got = json.loads(tar.extractfile("state/backup-meta.json").read())
        base = tar.extractfile("state/bot.db").read()
    assert got["schema"] == meta.SCHEMA == _accept.SCHEMA == 3
    assert (got["db_step"], got["db_rev"]) == _accept.head(base) == (STEP, REV)
    assert meta.accept(got, chat=False, db=base).ok and meta.accept(got, chat=False).ok


def test_a_partial_copy_names_the_step_of_the_base_of_the_server(services, monkeypatch, tmp_path):
    monkeypatch.setattr(cfg, "ENV_PATH", None)
    monkeypatch.setattr(cfg, "CONF_DIR", tmp_path / "noconf")
    monkeypatch.setattr(services, "db_snapshot_bytes", lambda path: (_ for _ in ()).throw(sqlite3.Error("DUMMY")))
    with tarfile.open(fileobj=io.BytesIO(services.build_backup_archive()), mode="r:gz") as tar:
        got = json.loads(tar.extractfile("state/backup-meta.json").read())
        assert "state/bot.db" not in tar.getnames()
    assert got["partial"] is True and (got["db_step"], got["db_rev"]) == (STEP, REV)


# ── база копии решает ────────────────────────────────────────────────────────

def test_a_base_without_steps_under_label_two_from_the_backup_floor_goes_through_the_step():
    got = decide(label(2, compat.BACKUP_FLOOR), head=(0, 0))
    assert got.ok and got.step1 and got.version == compat.BACKUP_FLOOR


@pytest.mark.parametrize("version", ["4.1.9", "3.4.0", ""])
def test_a_base_without_steps_below_the_backup_floor_is_too_old(version):
    got = decide(label(2, version), head=(0, 0))
    assert got.why == bm.TOO_OLD and not got.step1


def test_the_backup_floor_is_read_at_the_moment_of_the_check(monkeypatch):
    monkeypatch.setattr(compat, "BACKUP_FLOOR", "4.3.0")
    assert decide(label(2, "4.2.0"), head=(0, 0)).why == bm.TOO_OLD


def test_label_three_over_a_base_without_steps_is_not_a_copy():
    assert decide(label(3), head=(0, 0)).why == bm.NOT_BACKUP


def test_the_step_and_revision_of_the_code_are_taken_as_before():
    got = decide(label(3), head=(STEP, REV))
    assert got.ok and not got.step1
    assert decide(label(2), head=(STEP, REV)).ok, "сборка до метки 3 с той же базой"
    assert decide(label(3, "4.1.0"), head=(STEP, REV)).why == bm.TOO_OLD


@pytest.mark.parametrize("version", [NEW, "4.1.0", ""])
def test_another_revision_of_the_last_step_is_a_build_copy(version):
    assert decide(label(3, version), head=(STEP, REV + 1)).why == bm.BUILD_COPY
    assert decide(label(2, version), head=(STEP, REV + 1)).why == bm.BUILD_COPY


def test_a_base_ahead_of_the_code_is_newer():
    assert decide(label(3), head=(STEP + 1, 0)).why == bm.SCHEMA_NEWER


def test_a_base_between_zero_and_the_step_of_the_code_is_older(monkeypatch):
    two = (*migrate.STEPS, migrate.Step(STEP + 1, "9.9.9", "DUMMY", migrate.STEPS[-1].run, rev=1))
    monkeypatch.setattr(migrate, "STEPS", two)
    assert _accept.code_base() == (STEP + 1, 1)
    assert decide(label(3), head=(STEP, REV)).why == bm.SCHEMA_OLDER


def test_a_negative_step_is_not_a_base_of_this_product():
    assert decide(label(3), head=(-1, 0)).why == bm.NOT_BACKUP


def test_the_head_outranks_the_fields_of_the_label():
    assert decide(label(3, db_step=STEP + 5, db_rev=0), head=(STEP, REV)).ok
    assert decide(label(3), head=(STEP + 1, REV)).why == bm.SCHEMA_NEWER


def test_without_the_base_label_three_is_read_by_its_fields():
    assert decide(label(3)).ok
    assert decide(label(3, db_rev=REV + 1)).why == bm.BUILD_COPY
    assert decide(label(3, db_step=STEP + 1)).why == bm.SCHEMA_NEWER
    for broken in ({"db_step": None}, {"db_rev": "1"}, {"db_step": True}):
        assert decide(label(3, **broken)).why == bm.NOT_BACKUP, broken


def test_without_the_base_label_two_below_the_line_is_a_base_of_4x():
    got = decide(label(2, "4.2.1"))
    assert got.ok and got.step1
    assert decide(label(2, "4.1.0")).why == bm.TOO_OLD
    assert decide(label(2, "")).why == bm.TOO_OLD


def test_without_the_base_label_two_in_the_line_goes_by_its_version_as_before():
    got = decide(label(2, NEW))
    assert got.ok and not got.step1


@pytest.mark.parametrize("schema", [1, None, 4, "3"])
def test_a_label_of_another_schema_is_refused_as_before(schema):
    assert decide({**label(2), "schema": schema}, head=(STEP, REV)).why == bm.TOO_OLD


def test_no_label_and_a_gateway_copy_go_first():
    assert decide(None).why == bm.NOT_BACKUP and decide({}).why == bm.NOT_BACKUP
    assert decide(label(3, role="gw"), head=(STEP + 9, 0)).why == bm.GW_COPY
    assert decide({"role": "gw"}).why == bm.GW_COPY


# ── поколение и администратор ────────────────────────────────────────────────

def test_another_generation_is_refused_and_the_step_mark_stays():
    c = Calls(gen=2)
    got = decide(label(2, "4.2.0"), head=(0, 0), calls=c)
    assert got.why == bm.COPY_GENERATION and got.step1
    assert decide(label(3), head=(STEP, REV), calls=Calls(gen=0)).ok, "поколениями не управляем — не сверяем"
    c = Calls(gen=2)
    assert decide(label(3, awg_gen=0), calls=c).ok and "gen" not in c.n


def test_from_the_terminal_the_administrator_is_not_asked():
    c = Calls(here="1", copy=("2",), here_admins=("1",))
    assert decide(label(3), env="2", calls=c).ok and c.n == {"gen": 2}


def test_the_number_in_the_environment_of_the_copy_decides_first():
    c = Calls(here="1", copy=("2",), here_admins=("1",))
    assert decide(label(3), chat=True, env="1", calls=c).ok
    assert "copy" not in c.n and "here_admins" not in c.n, "своя по окружению — база копии не читается"
    c = Calls(here="1")
    assert decide(label(3), chat=True, env="", calls=c).ok and "here" not in c.n


def test_a_copy_whose_administrator_is_bound_to_the_same_account_is_own():
    c = Calls(here="1", copy=("777",), here_admins=("1", "777"))
    assert decide(label(3), chat=True, env="777", calls=c).ok


@pytest.mark.parametrize("theirs", [None, (), ("5",)])
def test_another_administrator_from_the_chat_is_refused(theirs):
    got = decide(label(2, "4.2.0"), head=(0, 0), chat=True, env="5", calls=Calls(here="1", copy=theirs,
                                                                                     here_admins=("1",)))
    assert got.why == bm.OTHER_ADMIN and got.step1


# ── слова исхода ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("why", [bm.NOT_BACKUP, bm.GW_COPY, bm.TOO_OLD, bm.COPY_GENERATION, bm.OTHER_ADMIN,
                                 bm.BUILD_COPY, bm.SCHEMA_NEWER, bm.SCHEMA_OLDER])
def test_every_refusal_has_its_words(why):
    for version in ("", NEW):
        text = meta.words(_accept.Verdict(why, version=version))
        assert text and "<" not in text.replace("<файл>", "") and not text.endswith(".")
    assert meta.words(_accept.Verdict()) == ""


def test_a_copy_through_the_step_is_a_good_copy_and_later_guards_keep_their_words():
    """Копия 4.x через шаг схемы годится: отвергнуть её могут только следующие сторожа — своими
    словами; копия 4.x ниже нижней границы копий называет её, а не линию совместимости."""
    assert meta.words(_accept.Verdict(step1=True, version="4.2.0")) == ""
    for why in (bm.COPY_GENERATION, bm.OTHER_ADMIN):
        assert meta.words(_accept.Verdict(why, step1=True, version="4.2.0")) == meta.words(_accept.Verdict(why))
    assert meta.check(label(2, "4.2.0", awg_gen=0), chat=False) == ""
    below = decide(label(2, "4.1.9"), head=(0, 0))
    assert below.floor == compat.BACKUP_FLOOR
    assert meta.words(below) == meta.words(_accept.Verdict(bm.TOO_OLD, version="4.1.9", floor=compat.BACKUP_FLOOR))
    assert compat.BACKUP_FLOOR in meta.words(below) and compat.COMPAT_FLOOR not in meta.words(below)
    assert decide(label(3, "4.1.0"), head=(STEP, REV)).floor == "", "своей схемы — линия совместимости, как прежде"


def test_a_copy_of_4x_whose_base_the_step_has_already_taken_goes_on_through_the_step():
    """Метка 2 с версией от нижней границы до линии над базой шага кода — база копии 4.x, уже
    переведённая во временном каталоге: годится тем же признаком; ниже границы и метка 3 — отказ."""
    got = decide(label(2, compat.BACKUP_FLOOR), head=(STEP, REV))
    assert got.ok and got.step1
    assert decide(label(2, "4.1.9"), head=(STEP, REV)).why == bm.TOO_OLD
    assert decide(label(2, compat.BACKUP_FLOOR), head=(STEP, REV + 1)).why == bm.BUILD_COPY
    assert decide(label(3, compat.BACKUP_FLOOR), head=(STEP, REV)).why == bm.TOO_OLD


def test_check_keeps_its_signature_for_the_merge_and_the_tools():
    assert meta.check(label(3, awg_gen=0), chat=False) == ""
    assert meta.check(None) == meta.words(_accept.Verdict(bm.NOT_BACKUP))


# ── администратор в базе копии ───────────────────────────────────────────────

def test_the_administrators_of_a_copy_are_read_from_its_base(tmp_path):
    from awgbot.agent.backups import plan
    assert plan.copy_admins(base_bytes(tmp_path, "two", admins=(41, 42))) == ("41", "42")
    assert plan.copy_admins(base_bytes(tmp_path, "none")) == ()
    assert plan.copy_admins(base_bytes(tmp_path, "former", fresh=False)) is None, "участников нет — копия 4.x"
    assert plan.copy_admins(b"DUMMY") is None


def _copy(services, *, env_admin: int, base: bytes) -> bytes:
    from awgbot.infra import awglock
    from awgbot.util import secrets_util
    step, rev = _accept.head(base) or (0, 0)
    got = label(3, cfg.INSTALLED_VERSION, awg_gen=awglock.generation(), db_step=step, db_rev=rev)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, raw in (("state/backup-meta.json", json.dumps(got).encode()),
                          ("state/env", f"ADMIN_ID={env_admin}\n".encode()), ("state/bot.db", base)):
            ti = tarfile.TarInfo(name)
            ti.size = len(raw)
            tar.addfile(ti, io.BytesIO(raw))
    return secrets_util.encrypt(buf.getvalue(), passphrase=PHRASE)


@pytest.fixture()
def chat(services, monkeypatch):
    """Здешний администратор: номер 1 в окружении и участник с привязками 1 и 777."""
    monkeypatch.setattr(cfg, "ADMIN_ID", 1)
    services.db.admin_sync(1)
    with services.db._tx():
        services.db._ident.bind(services.db._ident.holder("admin"), "telegram", "777", "2026-11-12T10:00:00+03:00")
    services.backup_set_passphrase(PHRASE)
    return services


def test_from_the_chat_a_copy_of_the_same_person_under_another_number_is_taken(chat, tmp_path):
    r = chat.inspect_backup(_copy(chat, env_admin=777, base=base_bytes(tmp_path, "c", admins=(777,))), "c.tgz.enc")
    assert r["ok"], r


def test_from_the_chat_a_copy_that_was_taken_by_its_number_is_still_taken(chat, tmp_path):
    """Главный риск: своя по номеру окружения копия, чей администратор в базе — другой
    аккаунт, раньше принималась и принимается."""
    r = chat.inspect_backup(_copy(chat, env_admin=1, base=base_bytes(tmp_path, "c", admins=(999,))), "c.tgz.enc")
    assert r["ok"], r


def test_from_the_chat_a_copy_of_another_person_is_refused(chat, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    r = chat.inspect_backup(_copy(chat, env_admin=5, base=base_bytes(tmp_path, "c", admins=(5,))), "c.tgz.enc")
    assert not r["ok"] and r["error"] == meta.words(_accept.Verdict(bm.OTHER_ADMIN)), r
    assert PHRASE not in json.dumps(r, ensure_ascii=False) and PHRASE not in caplog.text


def test_from_the_chat_a_copy_of_a_build_with_another_revision_is_refused(chat, tmp_path):
    con_path = tmp_path / "rev.db"
    con_path.write_bytes(base_bytes(tmp_path, "r", admins=(1,)))
    con = sqlite3.connect(con_path)
    con.execute(f"PRAGMA application_id = {REV + 1}")
    con.commit()
    con.close()
    r = chat.inspect_backup(_copy(chat, env_admin=1, base=con_path.read_bytes()), "c.tgz.enc")
    assert not r["ok"] and r["error"] == meta.words(_accept.Verdict(bm.BUILD_COPY)), r


def test_the_phrase_and_the_key_of_copies_are_not_in_the_label(chat, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(cfg, "ENV_PATH", None)
    monkeypatch.setattr(cfg, "CONF_DIR", tmp_path / "noconf")
    monkeypatch.setattr(cfg, "DB_PATH", chat.db.path)
    chat.db.set_state("backup_key", "DUMMY-random-key-of-old-copies")
    with tarfile.open(fileobj=io.BytesIO(chat.build_backup_archive()), mode="r:gz") as tar:
        text = tar.extractfile("state/backup-meta.json").read().decode()
    assert PHRASE not in text and "DUMMY-random-key-of-old-copies" not in text
    assert not {"backup_passphrase", "backup_key"} & set(json.loads(text))
    assert PHRASE not in caplog.text


# ── вырезка по реестру ───────────────────────────────────────────────────────

def test_the_snapshot_strips_exactly_what_the_registry_marks_out():
    """После переноса на реестр вырезается ровно прежнее: девять ключей пары, снимки списков,
    журнал данных и исходы действий, — состояние хвоста журнала и его переноса и очередь событий (она о
    живом процессе)."""
    from awgbot.bot.store import listsnap
    reg = owners.load()
    assert reg.state_forms(backup="out") == (FORMER_KEYS[:2] + ("rsv_jrn_out", "rsv_jrn_in") + TAIL_KEYS[:2]
                                             + FORMER_KEYS[4:] + TAIL_KEYS[2:])
    assert set(reg.state_forms(backup="out")) == set(FORMER_KEYS) | set(TAIL_KEYS)
    # сверх прежнего — адрес сервера, которым до него достучался шлюз: факт этого хоста, в копию не идёт
    assert reg.state_prefixes(backup="out") == (listsnap.PREFIX, "gwlink_srv_ep_")
    assert reg.tables("backup", "out") == FORMER_TABLES


def test_the_strip_takes_the_lists_of_the_registry(tmp_path):
    from awgbot.domain.backup.archive import _strip_foreign_share
    db = Database(str(tmp_path / "x.db"))
    db.init_schema()
    db.close()
    con = sqlite3.connect(tmp_path / "x.db")
    tables.ensure_state(con)
    for key in (*FORMER_KEYS, "list_snap:a", "list_snap:m:1:2", "rsv_peer_state", "nav_history:1", "db_line"):
        if state.has(con, key):
            state.change(con, key, "DUMMY")
        else:
            state.put(con, key, "DUMMY")
    con.execute("INSERT INTO kernel_idem (scope, key, print, state, boot, outcome, at, expires) "
                "VALUES ('cli', 'k', 'p', 'done', 'b', '{}', 1, 2)")
    con.execute("INSERT INTO action_log (at, actor, op, outcome) VALUES ('2026-11-12T10:00:00+03:00', 'cli:root', "
                "'devices.add', 'ok')")
    con.commit()
    _strip_foreign_share(con)
    left = {k for k in (*FORMER_KEYS, "list_snap:a", "list_snap:m:1:2") if state.has(con, k)}
    assert not left, left
    assert all(state.get(con, k) == "DUMMY" for k in ("rsv_peer_state", "nav_history:1", "db_line"))
    assert all(con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0 for t in FORMER_TABLES)
    assert con.execute("SELECT COUNT(*) FROM action_log").fetchone()[0] == 1, "журнал действий в копию идёт"
    con.close()


def test_the_snapshot_for_a_copy_does_not_carry_the_tail_state(tmp_path):
    """Отметка хвоста, отметка своего переноса и отложенные ключи хвоста — о строках журнала, которых в
    копии нет: снимок базы для копии их не несёт; соседнее состояние пары — несёт."""
    from awgbot.agent.backups import _archive
    db = Database(str(tmp_path / "x.db"))
    db.init_schema()
    for key in (*TAIL_KEYS, "rsv_peer_state"):
        db.set_state(key, '{"DUMMY": 1}')
    path = db.path
    db.close()
    raw = _archive.db_snapshot_bytes(path)
    assert raw
    (tmp_path / "copy.db").write_bytes(raw)
    con = sqlite3.connect(tmp_path / "copy.db")
    try:
        assert [k for k in TAIL_KEYS if state.has(con, k)] == []
        assert state.get(con, "rsv_peer_state") == '{"DUMMY": 1}'
    finally:
        con.close()


def test_a_base_without_state_tables_is_left_as_it_was():
    from awgbot.domain.backup.archive import _strip_foreign_share
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE kernel_idem (k)")
    con.execute("INSERT INTO kernel_idem VALUES (1)")
    con.commit()
    _strip_foreign_share(con)
    assert con.execute("SELECT COUNT(*) FROM kernel_idem").fetchone()[0] == 1, "без таблиц состояния — ничего"


# ── нижняя граница копий ─────────────────────────────────────────────────────

def test_the_backup_floor_sits_beside_the_line_and_is_not_in_the_beacon():
    from pathlib import Path
    assert compat.BACKUP_FLOOR == "4.2.0"
    assert compat.below_floor("4.1.9", compat.BACKUP_FLOOR) and not compat.below_floor("4.2.0", compat.BACKUP_FLOOR)
    assert compat.below_floor("4.2.0") == compat.below_floor("4.2.0", compat.COMPAT_FLOOR)
    beacon = Path(compat.__file__).resolve().parents[1] / "core" / "compat.py"
    assert "BACKUP_FLOOR" not in beacon.read_text(encoding="utf-8")
