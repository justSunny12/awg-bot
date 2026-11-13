"""Копии 4.2.0 через шаг схемы: база копии переводится тем же шагом, что при обновлении.

Что проверяется на копиях наборов `tests/fixtures/db420/` (сняты кодом тега, боевое
шифрование):
- перевод базы распакованной копии (`legacy42.migrate_copy`) даёт ту же базу, что
  обновление установки с этой базой (`Database.migrate_schema`) с администратором из
  окружения копии, — по схеме, номеру, таблицам и строкам; итог — одним файлом;
- база уже на шагах не трогается, повтор ничего не меняет;
- ключ состояния без владельца — отказ с его именем, база копии в прежней схеме;
- переведённую копию правило приёма берёт тем же признаком «через шаг», выпуск копии не
  нужен (`restore_release` — «same»), терминальные входы видят базу по заголовку;
- копия 4.x ниже нижней границы копий — отказ, называющий её; копия промежуточной
  сборки — отказ до перевода;
- осмотр из чата строит план по переведённой копии, временное убирается, фраза
  копий не попадает ни в ответ, ни в журнал;
- замок записи: после отказа замка шаг проходит и коммитит как прежде.

Цена ошибки: копия 4.2.0, восстановленная на 5.0.0 без шага или с другим шагом, —
сервер с базой, которую код не читает, или с данными не там, где их ищут; отказ шага
посреди остановленной службы — простой без причины.
"""
from __future__ import annotations

import io
import json
import logging
import os
import shutil
import sqlite3
import tarfile
import tempfile
from pathlib import Path

import pytest

from awgbot.agent.backups import _accept, legacy42
from awgbot.agent.backups import model as bm
from awgbot.agent.kernel.steps import s001
from awgbot.common import compat
from awgbot.common import config as cfg
from awgbot.domain.backup import meta
from awgbot.infra.db import Database
from awgbot.infra.db.schema.ddl import statements
from tests.integration import _copy42 as c42

pytestmark = pytest.mark.integration

STEP, REV = _accept.code_base()
ALL_STEPS = tuple(range(1, STEP + 1))                  # шаги, которые проходит база копии 4.2.0


def _migrated(copy, admin):
    return legacy42.migrate_copy(str(copy), admin_id=admin, schema=statements())


# ── перевод: та же база, что обновление ─────────────────────────────────────

@pytest.mark.parametrize("name", c42.SETS)
def test_the_step_over_a_copy_gives_the_base_the_update_gives(name, tmp_path, monkeypatch):
    assert set(c42.SETS) >= {"users", "pair_two_admins"}
    c42.frozen(monkeypatch)
    copy = c42.unpack(name, tmp_path / "copy")
    assert c42.head(c42.base_of(copy)) == (0, 0), "база копии 4.2.0 шагов не проходила"
    upd = tmp_path / "update" / "bot.db"
    upd.parent.mkdir()
    shutil.copyfile(c42.base_of(copy), upd)
    admin = c42.env_admin(name)
    facts = _migrated(copy, admin)
    assert facts.ok and (facts.before, facts.after, facts.steps, facts.admin) == (0, STEP, ALL_STEPS, admin), facts
    monkeypatch.setattr(cfg, "ADMIN_ID", admin)            # обновление берёт администратора из окружения установки
    db = Database(str(upd))
    try:
        report = db.migrate_schema()
    finally:
        db.close()
    assert tuple(s.number for s in report.steps) == ALL_STEPS
    got, want = c42.dump(c42.base_of(copy)), c42.dump(upd)
    assert got.keys() == want.keys()
    assert [k for k in got if got[k] != want[k]] == []
    assert got["head"] == (STEP, REV)
    assert not (copy / "state" / "bot.db-wal").exists(), "база копии — не одним файлом"
    con = sqlite3.connect(str(c42.base_of(copy)))
    try:
        assert con.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        assert con.execute("SELECT COUNT(*) FROM participant_roles WHERE role = 'admin'").fetchone()[0] == 1
        assert con.execute("SELECT i.subject FROM identities i JOIN participant_roles r ON r.participant_id = "
                           "i.participant_id WHERE r.role = 'admin' AND i.provider = 'telegram'").fetchone()[0] == \
            str(admin), "шаг шёл с администратором окружения копии"
    finally:
        con.close()


def test_a_base_on_the_steps_is_left_alone_and_a_second_pass_changes_nothing(tmp_path):
    copy = c42.unpack("users", tmp_path / "copy")
    assert _migrated(copy, c42.env_admin("users")).steps == ALL_STEPS
    before = c42.base_of(copy).read_bytes()
    again = _migrated(copy, c42.env_admin("users"))
    assert again.ok and (again.before, again.after, again.steps) == (STEP, STEP, ())
    assert c42.base_of(copy).read_bytes() == before


def test_no_base_or_a_base_without_tables_is_unreadable(tmp_path):
    assert _migrated(tmp_path, 1).why == bm.DB_UNREADABLE
    (tmp_path / "state").mkdir()
    sqlite3.connect(str(tmp_path / "state" / "bot.db")).close()
    assert _migrated(tmp_path, 1).why == bm.DB_UNREADABLE
    con = sqlite3.connect(str(tmp_path / "state" / "bot.db"))
    con.execute("PRAGMA user_version = 0")
    con.execute("CREATE TABLE t (v)")
    con.execute("DROP TABLE t")
    con.commit()
    con.close()
    assert _migrated(tmp_path, 1).why == bm.DB_UNREADABLE, "пустая база не «досоздаётся» номером схемы"
    assert c42.head(tmp_path / "state" / "bot.db")[0] == 0


def _plant(copy, *keys: str) -> None:
    con = sqlite3.connect(str(c42.base_of(copy)))
    con.executemany(f"INSERT INTO {s001.FORMER} (key, value) VALUES (?, 'DUMMY')", [(k,) for k in keys])
    con.commit()
    con.close()


def test_a_key_without_an_owner_refuses_with_its_name_and_leaves_the_copy_as_it_was(tmp_path, caplog):
    copy = c42.unpack("users", tmp_path / "copy")
    _plant(copy, "zz_nobody_knows")
    with caplog.at_level(logging.ERROR, logger="awgbot.kernel"):
        facts = _migrated(copy, c42.env_admin("users"))
    assert not facts.ok and facts.why == "state_unowned" and facts.keys == ("zz_nobody_knows",)
    assert "zz_nobody_knows" in facts.detail and "zz_nobody_knows" in meta.step_words(facts.why, facts.detail)
    con = sqlite3.connect(str(c42.base_of(copy)))
    try:
        assert con.execute("PRAGMA user_version").fetchone()[0] == 0
        assert con.execute(f"SELECT COUNT(*) FROM {s001.FORMER} WHERE key = 'zz_nobody_knows'").fetchone()[0] == 1
        assert "st_kernel" not in {r[0] for r in con.execute("SELECT name FROM sqlite_master")}
    finally:
        con.close()


def test_after_a_refused_lock_the_step_commits_as_before(tmp_path, monkeypatch):
    """Шаг берёт замок записи с первой строки: копию держит другой писатель — шаг отказывает
    ошибкой замка, база не тронута; замок отпущен — тот же вызов проходит и коммитит."""
    monkeypatch.setattr(legacy42, "BUSY_MS", 50)
    copy = c42.unpack("users", tmp_path / "copy")
    holder = sqlite3.connect(str(c42.base_of(copy)), isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(sqlite3.OperationalError):
            _migrated(copy, c42.env_admin("users"))
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert c42.head(c42.base_of(copy))[0] == 0
    facts = _migrated(copy, c42.env_admin("users"))
    assert facts.ok and facts.steps == ALL_STEPS and c42.head(c42.base_of(copy)) == (STEP, REV)


# ── правило приёма, выпуск и терминальные входы ─────────────────────────────

@pytest.mark.parametrize("name", c42.SETS)
def test_the_rule_takes_the_copy_before_and_after_the_step_and_no_release_is_needed(name, tmp_path, capsys):
    from tools import check_backup, restore_merge, restore_release
    copy = c42.unpack(name, tmp_path / "copy")
    lbl = c42.label(name)
    raw = c42.base_of(copy).read_bytes()
    assert legacy42.former(lbl) and legacy42.needs_step(raw)
    assert meta.accept(lbl, chat=False, db=raw).step1 and meta.check(lbl, chat=False, db=raw) == ""
    metap = str(copy / "state" / "backup-meta.json")
    assert check_backup.main(["--meta", metap]) == 0 and capsys.readouterr().out.split() == [check_backup.STEP1]
    assert restore_merge.main(["--migrate", str(copy)]) == 0
    raw = c42.base_of(copy).read_bytes()
    assert _accept.head(raw) == (STEP, REV) and not legacy42.needs_step(raw)
    got = meta.accept(lbl, chat=False, db=raw)
    assert got.ok and got.step1, "переведённая база копии 4.x — та же копия через шаг"
    capsys.readouterr()
    assert check_backup.main(["--meta", metap, "--db", str(c42.base_of(copy))]) == 0
    assert capsys.readouterr().out.split() == [check_backup.STEP1]
    assert restore_release.main(["--meta", metap, "--out", str(tmp_path / "rel.tgz")]) == 0
    assert capsys.readouterr().out.splitlines() == ["same"] and not (tmp_path / "rel.tgz").exists()


@pytest.mark.parametrize("schema", [2, 3])
def test_a_copy_of_a_branch_build_is_refused_by_the_head_of_its_base(schema, tmp_path, capsys):
    """Копия промежуточной сборки: база на шаге кода другой редакции (на ней шаг дописывался).
    Отказ по заголовку базы, а не по метке, — и с меткой 3 этой сборки, и с меткой 2; база не
    тронута, шага нет."""
    from tools import check_backup, restore_merge
    copy = c42.unpack("users", tmp_path / "copy")
    assert restore_merge.main(["--migrate", str(copy)]) == 0
    con = sqlite3.connect(str(c42.base_of(copy)))
    con.execute(f"PRAGMA application_id = {REV + 1}")
    con.commit()
    con.close()
    if schema == 3:
        lbl = {**c42.label("users"), "schema": 3, "version": "4.9.0", "db_step": STEP, "db_rev": REV}
        (copy / "state" / "backup-meta.json").write_text(json.dumps(lbl), encoding="utf-8")
    before = c42.base_of(copy).read_bytes()
    capsys.readouterr()
    assert check_backup.main(["--meta", str(copy / "state" / "backup-meta.json")]) == 1
    err = capsys.readouterr()
    assert err.err.strip() == meta.words(_accept.Verdict(bm.BUILD_COPY)) and err.out == ""
    assert restore_merge.main(["--plan", str(copy)]) == 1
    assert capsys.readouterr().err.strip() == meta.words(_accept.Verdict(bm.BUILD_COPY))
    assert restore_merge.main(["--migrate", str(copy)]) == 0, "база на шагах — переводить нечего"
    assert c42.base_of(copy).read_bytes() == before


def test_a_refused_step_from_the_terminal_names_the_key(tmp_path, capsys):
    from tools import restore_merge
    copy = c42.unpack("pair_two_admins", tmp_path / "copy")
    _plant(copy, "zz_nobody_knows", "zz_other_3")
    assert restore_merge.main(["--migrate", str(copy)]) == 1
    err = capsys.readouterr().err
    assert "zz_nobody_knows" in err and "zz_other_3" in err and err.count("\n") == 1, err
    assert c42.head(c42.base_of(copy))[0] == 0


def test_a_copy_of_4x_below_the_backup_floor_names_that_line(tmp_path, capsys):
    from tools import check_backup
    copy = c42.unpack("users", tmp_path / "copy")
    lbl = {**c42.label("users"), "version": "4.1.0"}
    (copy / "state" / "backup-meta.json").write_text(json.dumps(lbl), encoding="utf-8")
    assert check_backup.main(["--meta", str(copy / "state" / "backup-meta.json")]) == 1
    err = capsys.readouterr().err.strip()
    assert err == meta.words(_accept.Verdict(bm.TOO_OLD, version="4.1.0", floor=compat.BACKUP_FLOOR))
    assert compat.BACKUP_FLOOR in err and compat.COMPAT_FLOOR not in err
    assert meta.accept(lbl, chat=False, db=c42.base_of(copy).read_bytes()).floor == compat.BACKUP_FLOOR
    assert meta.accept(lbl, chat=False).floor == compat.BACKUP_FLOOR, "без базы под рукой — та же линия"


def test_a_copy_of_4x_later_guards_still_refuse_with_their_words():
    lbl = c42.label("users")
    raw = c42.member("users", "state/bot.db")
    assert meta.words(_accept.Verdict(step1=True, version="4.2.0")) == ""
    for why in (bm.COPY_GENERATION, bm.OTHER_ADMIN):
        assert meta.words(_accept.Verdict(why, step1=True, version="4.2.0")) == meta.words(_accept.Verdict(why))
    got = meta.accept(lbl, admin_id_copy="100000001", chat=True, db=raw)
    assert got.why == bm.OTHER_ADMIN and got.step1, "здешний администратор другой — из чата отказ важнее шага"


# ── осмотр из чата ──────────────────────────────────────────────────────────

@pytest.fixture()
def chat(services, monkeypatch):
    """Здешний администратор — тот же, что в окружении копий наборов; фраза копий задана."""
    from nacl import pwhash
    from awgbot.util import secrets_util
    admin = c42.env_admin("users")
    monkeypatch.setattr(cfg, "ADMIN_ID", admin)
    services.db.admin_sync(admin)
    services.backup_set_passphrase(c42.phrase())
    monkeypatch.setattr(secrets_util, "_OPS", pwhash.argon2id.OPSLIMIT_MODERATE)
    monkeypatch.setattr(secrets_util, "_MEM", pwhash.argon2id.MEMLIMIT_MODERATE)
    return services


@pytest.fixture()
def roots(monkeypatch, tmp_path):
    """Каталоги, которые осмотр брал под временное: имена и судьба после ответа."""
    seen: list[str] = []
    real = tempfile.TemporaryDirectory

    class _Seen(real):                                     # type: ignore[valid-type,misc]
        def __init__(self, *a, **kw):
            kw["dir"] = str(tmp_path)
            super().__init__(*a, **kw)
            seen.append(self.name)

    monkeypatch.setattr(tempfile, "TemporaryDirectory", _Seen)
    return seen


def _reencrypted(planted: str) -> bytes:
    """Копия набора `users` с ключом без владельца в базе — тем же архивом и фразой."""
    from awgbot.util import secrets_util
    src = tarfile.open(fileobj=io.BytesIO(c42.plain("users")), mode="r:*")
    buf = io.BytesIO()
    with src, tarfile.open(fileobj=buf, mode="w:gz") as out, tempfile.TemporaryDirectory() as d:
        for ti in src.getmembers():
            raw = src.extractfile(ti).read()
            if ti.name == "state/bot.db":
                path = os.path.join(d, "bot.db")
                with open(path, "wb") as f:
                    f.write(raw)
                con = sqlite3.connect(path)
                con.execute(f"INSERT INTO {s001.FORMER} (key, value) VALUES (?, 'DUMMY')", (planted,))
                con.commit()
                con.close()
                with open(path, "rb") as f:
                    raw = f.read()
            ti.size = len(raw)
            out.addfile(ti, io.BytesIO(raw))
    with c42._fighting_params():
        return secrets_util.encrypt(buf.getvalue(), passphrase=c42.phrase())


def test_from_the_chat_the_plan_is_built_on_the_stepped_copy_and_the_temporary_goes(chat, roots, caplog,
                                                                                     monkeypatch):
    from awgbot.agent.backups import plan as agent_plan
    seen = []
    orig = agent_plan.plan_for_dir

    def spy(label, copy_dir, **kw):
        seen.append(c42.head(c42.base_of(Path(copy_dir))))
        return orig(label, copy_dir, **kw)

    monkeypatch.setattr(agent_plan, "plan_for_dir", spy)
    caplog.set_level(logging.DEBUG)
    r = chat.inspect_backup(c42.blob("users"), "awg-bot-backup-main-x.tgz.enc")
    assert r["ok"], r
    assert seen == [(STEP, REV)], "план — не по переведённой базе"
    assert r["plan"]["release"]["kind"] == "same", "у копии 4.x перехода на выпуск нет"
    assert roots and not any(os.path.exists(d) for d in roots), "временное осталось"
    assert c42.phrase() not in json.dumps(r, ensure_ascii=False) and c42.phrase() not in caplog.text
    assert not any(c42.phrase() in d for d in roots)


def test_from_the_chat_the_plan_is_the_one_the_terminal_builds(chat, tmp_path, capsys, monkeypatch):
    """План в вопросе и план терминала после перевода — одна подпись: после остановки службы
    слияние сверяет их и не отказывает зря."""
    from awgbot.agent.backups._plantypes import Plan
    from tools import restore_merge
    monkeypatch.setattr(cfg, "DB_PATH", chat.db.path)
    r = chat.inspect_backup(c42.blob("users"), "awg-bot-backup-main-x.tgz.enc")
    assert r["ok"], r
    copy = c42.unpack("users", tmp_path / "copy")
    assert restore_merge.main(["--migrate", str(copy)]) == 0
    saved = tmp_path / "plan.json"
    assert restore_merge.main(["--plan", str(copy), "--save", str(saved)]) == 0
    capsys.readouterr()
    term = Plan.from_dict(json.loads(saved.read_text(encoding="utf-8")))
    assert Plan.from_dict(r["plan"]).signature() == term.signature()


def test_from_the_chat_a_refused_step_names_the_key_and_leaves_nothing(chat, roots):
    r = chat.inspect_backup(_reencrypted("zz_nobody_knows"), "awg-bot-backup-main-x.tgz.enc")
    from awgbot.agent.kernel.errors import StepUnownedError
    from awgbot.agent.kernel.steps.s001 import state as s001_state
    detail = str(StepUnownedError(1, s001_state.TITLE, ("zz_nobody_knows",)))
    assert not r["ok"] and r["error"] == meta.step_words(StepUnownedError.why, detail), r
    assert roots and not any(os.path.exists(d) for d in roots)


def test_from_the_contract_a_refused_step_is_step_failed_with_the_kernel_code_and_the_key(chat, roots, tmp_path):
    """Тот же отказ шага операцией договора `inspect`: кодом `step_failed` с причиной ядра
    и ключами, а не внутренней ошибкой; слова прежнего пути — прежние (тест выше)."""
    from awgbot.agent.kernel.errors import StepUnownedError
    from awgbot.agent.kernel.steps.s001 import state as s001_state
    from awgbot.proto.errors import ApiError
    src = tmp_path / "copy.tgz.enc"
    src.write_bytes(_reencrypted("zz_nobody_knows"))
    with pytest.raises(ApiError) as e:
        chat.agent.backups.inspect(os.open(src, os.O_RDONLY), "awg-bot-backup-main-x.tgz.enc")
    assert e.value.name == "failed"
    detail = str(StepUnownedError(1, s001_state.TITLE, ("zz_nobody_knows",)))
    assert dict(e.value.data) == {"why": bm.STEP_FAILED, "cause": StepUnownedError.why, "detail": detail,
                                  "keys": ["zz_nobody_knows"]}
    assert roots and not any(os.path.exists(d) for d in roots)
