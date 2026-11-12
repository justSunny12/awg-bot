"""Модуль копий агента (`agent/backups`): прежние пути — те же объекты; ключи — модуля
в реестре и пишутся, как писал прежний слой; секрет копий не выходит наружу ни
ответом, ни отказом, ни строкой журнала; память процесса одна на экземпляр прежнего
слоя; подмены на прежнем пути доходят до тела; ожидание шлюзов после восстановления —
фактами и под замком записи; месяц копии — фактами планировщику; почта, выпуск копии,
запуск восстановления и маркеры — через порты.

Цена ошибки: секрет копий в отказе или журнале уходит в чат и в журнал хоста —
шифрование теряет смысл; память «копия частичная» у второй сборки модуля — подпись
копии без базы молчит о том, что базы нет; срок, сжатый на прежнем пути, до тела не
дошёл — тест и стенд ждут десять минут или проходят мимо.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import timedelta

import pytest

from awgbot.agent.backups import _archive, _events, _inspect, _restore, _slots, _wait
from awgbot.agent.backups._crypto import MIN_PASSPHRASE_LEN, PASSPHRASE_KEY, BackupKeyMissing
from awgbot.agent.backups.live import Live
from awgbot.agent.backups.ops import Backups
from awgbot.agent.kernel.db import COUNTERS
from tests.backupsstand import MAGIC, Account, Gw, MailDown, ReleaseDown, Stand

pytestmark = pytest.mark.unit

PHRASE = "DUMMY-phrase-of-the-copies"
KEY = "DUMMY-random-key-of-old-copies"


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path)
    yield s
    s.close()


# ── прежние пути ─────────────────────────────────────────────────────────────

def test_the_previous_paths_are_the_same_modules():
    from awgbot.agent.backups import plan as new_plan
    from awgbot.agent.backups import relay as new_relay
    from awgbot.domain.backup import plan, relay
    assert plan is new_plan and relay is new_relay
    assert plan.SITE is not None, "прежний путь плана не поставил место установки"


@pytest.mark.parametrize("path, name, new", [
    ("awgbot.domain.backup.crypto", "BackupKeyMissing", BackupKeyMissing),
    ("awgbot.domain.backup.crypto", "MIN_PASSPHRASE_LEN", MIN_PASSPHRASE_LEN),
    ("awgbot.domain.backup.inspect", "OPEN_REFUSAL", _inspect.OPEN_REFUSAL),
    ("awgbot.domain.backup.inspect", "NOT_BACKUP", _inspect.NOT_BACKUP),
    ("awgbot.domain.backup.inspect", "RANDOM_KEY", _inspect.RANDOM_KEY),
    ("awgbot.domain.backup.inspect", "TERMINAL", _inspect.TERMINAL),
    ("awgbot.domain.backup.inspect", "TOO_BIG", _inspect.TOO_BIG),
    ("awgbot.domain.services.backups", "BackupBusy", _slots.BackupBusy),
    ("awgbot.domain.services.backups", "EVENT_KEY", _events.EVENT_KEY),
    ("awgbot.domain.services.backups", "EVENT_FILE_KEY", _events.EVENT_FILE_KEY),
    ("awgbot.domain.services.backups", "EVENT_SETTLE_S", _events.EVENT_SETTLE_S),
])
def test_the_previous_path_gives_the_same_object(path, name, new):
    import importlib
    assert getattr(importlib.import_module(path), name) is new


def test_the_rollback_entry_strips_on_one_connection(tmp_path):
    """Откат на прежний выпуск зовёт вырезку по прежнему пути с одним соединением."""
    from awgbot.agent.kernel import state, tables
    from awgbot.domain.backup.archive import _strip_foreign_share
    con = sqlite3.connect(tmp_path / "x.db")
    tables.ensure_state(con)
    for key in ("rsv_pkg_in", "list_snap:a", "db_line"):
        state.put(con, key, "DUMMY")
    con.commit()
    _strip_foreign_share(con)
    assert state.get(con, "rsv_pkg_in") is None and state.get(con, "list_snap:a") is None
    assert state.get(con, "db_line") == "DUMMY"
    con.close()


# ── ключи ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("key", [PASSPHRASE_KEY, _events.EVENT_KEY, _events.EVENT_FILE_KEY, _events.MONTH_KEY,
                                 _events.NOKEY_KEY, _wait.WAIT_KEY])
def test_the_state_keys_are_the_module_s_in_the_registry(key):
    from awgbot.proto import owners
    rec = owners.load().find_state(key)
    assert rec is not None and rec.owner == "agent.backups" and rec.replica != "in", (key, rec)


def test_the_same_value_is_not_written_and_writes_are_counters(st):
    st.bk.phrase_set(PHRASE)
    st.bk.phrase_set(f"  {PHRASE}  ")
    assert st.kinds == [COUNTERS] and st.key(PASSPHRASE_KEY) == PHRASE


# ── секрет копий наружу не выходит ───────────────────────────────────────────

def test_the_phrase_and_the_old_key_never_leave_the_module(st, caplog):
    caplog.set_level(logging.DEBUG)
    st.plant("backup_key", KEY)
    st.w.gateways[1] = Gw(1, "awglink", "DUMMY")
    st.w.seen[1], st.w.keep[1] = "2026-11-11T10:00:00+03:00", {"at": "2026-11-11T10:00:00+03:00"}
    with pytest.raises(ValueError) as short:
        st.bk._phrase_put(PHRASE[:MIN_PASSPHRASE_LEN - 1])
    st.bk.phrase_set(PHRASE)
    answers = [str(short.value), st.bk.encryption_mode(), st.bk.encryption_enabled(), st.bk.channel(),
               st.bk.slot_states(), st.bk.caption(), st.bk.rekey_busy()]
    other = Stand(st.root / "other")
    other.bk.phrase_set("DUMMY-another-phrase")
    blob = other.bk.p.crypt.encrypt(json.dumps({"schema": 2}).encode(), other.bk.enc_kwargs() or {})
    other.close()
    answers.append(st.bk._inspect_dict(blob, "awg-bot-backup-main-x.tgz.enc"))
    st.w.snapshot = lambda path: (_ for _ in ()).throw(OSError("DUMMY disk"))
    answers.append(st.bk.write_archive("main", st.bk.extra()))
    seen = repr(answers) + caplog.text
    assert PHRASE not in seen and KEY not in seen, seen
    assert answers[1] == "passphrase" and answers[2] is True


def test_the_phrase_does_not_leave_the_legacy_methods_either(services, monkeypatch, caplog):
    import awgbot.common.config as cfg
    from awgbot.infra import awg
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(cfg, "DB_PATH", services.db.path)
    monkeypatch.setattr(awg, "read_local", lambda p: (_ for _ in ()).throw(awg.AwgError("DUMMY")))
    services.backup_set_passphrase(PHRASE)
    [path] = services.make_backup()
    blob = open(path, "rb").read()
    services.backup_set_passphrase("DUMMY-another-phrase")
    seen = repr([services.inspect_backup(blob, "x.tgz.enc"), services.backup_caption(),
                 services.backup_encryption_mode(), services.backup_slot_states()]) + caplog.text
    assert PHRASE not in seen and "DUMMY-another-phrase" not in seen, seen


# ── память процесса ──────────────────────────────────────────────────────────

def test_the_partial_mark_is_one_per_legacy_instance(services, monkeypatch):
    """Вторая сборка агента над тем же экземпляром прежнего слоя видит, что последняя
    копия частичная: подпись копии строится сразу после снятия, но любой сборкой."""
    from awgbot.domain.services import agentports_backups, agentwire
    monkeypatch.setattr(services, "db_snapshot_bytes", lambda path: (_ for _ in ()).throw(OSError("DUMMY")))
    services.backup_set_passphrase(PHRASE)
    services.make_backup()
    again = agentwire.build(services).backups
    assert again is not services.agent.backups and again.live is services.agent.backups.live
    assert again.caption().partial is True and agentports_backups.live(services).partial is True


def test_a_module_without_assembly_keeps_its_own_memory(st, tmp_path):
    st.bk.phrase_set(PHRASE)
    st.w.snapshot = lambda path: (_ for _ in ()).throw(OSError("DUMMY"))
    [path] = st.bk._make_paths()
    assert _archive.PARTIAL_MARK + "-" in path and st.bk.caption().partial is True
    st.w.snapshot = lambda path: b"DUMMY-DB"
    st.bk._make_paths()
    assert st.bk.caption().partial is False
    other = Stand(tmp_path / "other", live=Live())
    assert other.bk.caption().partial is False
    other.close()


# ── подмены на прежнем пути ──────────────────────────────────────────────────

def test_the_settle_time_patched_on_the_previous_path_reaches_the_body(services, monkeypatch):
    services.backup_set_passphrase(PHRASE)
    services.backup_event_mark("host")
    assert services.backup_event_take() is None, "копия по событию раньше срока"
    monkeypatch.setattr("awgbot.domain.services.backups.EVENT_SETTLE_S", 0)
    due = services.backup_event_take()
    assert due and due["why"] == [{"kind": "host"}]


def test_the_wait_patched_on_the_instance_is_what_the_body_reads(services, monkeypatch):
    read = []
    real = services._wait
    monkeypatch.setattr(services, "_wait", lambda: read.append(1) or real())
    services.restore_wait_start({"slots": [{"slot": 1, "case": "same", "name": "DUMMY"}]})
    services.restore_wait_hello(1)
    assert len(read) == 2, "тело читает ожидание мимо подмены на экземпляре"


# ── копия по событию и кто её держит ─────────────────────────────────────────

def test_who_holds_the_copy_is_asked_in_the_previous_order(st):
    st.w.gateways[2] = Gw(2, "awglink2")
    st.w.rekeying.add(2)
    assert st.bk.rekey_busy() == _slots.BackupBusy(2, "gw2", False)
    assert st.w.calls == [("join_busy",), ("invite_live",), ("rekey_active", 2)]
    st.w.invite = True
    assert st.bk.rekey_busy().joining is True and st.bk.rekey_busy().slot == 0
    st.w.joining = (3, "DUMMY")
    assert st.bk.rekey_busy() == _slots.BackupBusy(3, "DUMMY", True)


def test_an_event_copy_waits_for_the_settle_time_and_for_whoever_holds_it(st):
    st.bk.phrase_set(PHRASE)
    st.w.gateways[1] = Gw(1, "awglink", "DUMMY", "pi")
    st.bk.event_mark("rekey", 1)
    st.bk.event_mark("rekey", 1)
    due = json.loads(st.key(_events.EVENT_KEY) or "{}")
    assert due["why"] == [{"kind": "rekey", "name": "pi", "label": "DUMMY", "slot": 1}]
    assert st.bk.event_take() is None
    st.at += timedelta(seconds=st.w.settle)
    st.w.joining = (1, "pi")
    assert st.bk.event_take() is None
    st.w.joining = None
    assert st.bk.event_take() == due
    [path] = st.bk.event_paths(due)
    assert st.bk.event_paths(due) == [path] and st.w.calls.count(("make",)) == 1, "собрано второй раз"
    st.bk.event_done(due["at"])
    assert st.key(_events.EVENT_KEY) == "" and st.key(_events.EVENT_FILE_KEY) == ""


def test_without_the_phrase_or_with_copies_off_no_event_is_marked(st):
    st.bk.event_mark("host")
    assert st.key(_events.EVENT_KEY) is None
    st.bk.phrase_set(PHRASE)
    st.w.enabled = False
    st.bk.event_mark("host")
    assert st.key(_events.EVENT_KEY) is None


# ── месяц копии — факты планировщику ─────────────────────────────────────────

def test_the_month_is_the_clock_s_and_closed_by_the_module(st):
    assert st.bk.month() == _events.Month("2026-11", None)
    st.bk.month_done("2026-11")
    assert st.bk.month().last == "2026-11" and st.key(_events.MONTH_KEY) == "2026-11"
    assert st.bk.nokey_noticed() == ""
    st.bk.nokey_noted("2026-11")
    assert st.bk.nokey_noticed() == "2026-11"


# ── почта ────────────────────────────────────────────────────────────────────

def test_mail_without_a_box_or_a_phrase_is_refused_by_the_mail_class(st):
    with pytest.raises(MailDown):
        st.bk.email_send([], "DUMMY", "DUMMY")
    st.w.account = Account()
    with pytest.raises(MailDown):
        st.bk.email_send([], "DUMMY", "DUMMY")
    assert not [c for c in st.w.calls if c[0] in ("send", "mark_ok")]


def test_mail_goes_to_the_box_itself_and_marks_it_after_sending(st, tmp_path):
    st.bk.phrase_set(PHRASE)
    st.w.account = Account()
    f = tmp_path / "a.tgz.enc"
    f.write_bytes(b"DUMMY")
    st.bk.email_send([str(f)], "subj", "body")
    assert st.w.calls == [("send", "box@example.org", "subj", "body", ["a.tgz.enc"]), ("mark_ok",)]
    st.w.calls.clear()
    st.w.send_fails = RuntimeError("DUMMY")
    with pytest.raises(RuntimeError):
        st.bk.email_send([str(f)], "subj", "body")
    assert ("mark_ok",) not in st.w.calls


# ── после восстановления: ждём шлюзы ─────────────────────────────────────────

REPORT = {"empty": True, "slots": [{"slot": 2, "case": "same", "name": "b"}, {"slot": 1, "case": "rekeyed", "name": "a"},
                                   {"slot": 3, "case": "removed", "name": "c"}, {"slot": 4, "case": "same"}]}


def test_the_wait_answers_with_facts(st):
    st.w.sessions.add(4)
    back = st.bk._wait_start(REPORT)
    assert [b.slot for b in back] == [4], "шлюз на связи до отчёта ждут"
    assert st.bk._wait_hello(3) is None and st.bk._wait_hello(2).rec["name"] == "b"
    assert st.bk._wait_hello(2) is None, "второе «на связи»"
    st.at += timedelta(minutes=st.w.wait_min) - timedelta(seconds=1)
    assert st.bk._wait_tick() is None
    st.at += timedelta(seconds=1)
    late = st.bk._wait_tick()
    assert late == _wait.Late(True, (_wait.Back(1, {"name": "a", "label": "", "link_if": ""}),))
    assert st.key(_wait.WAIT_KEY) == "" and st.bk._wait_tick() is None


def test_the_wait_is_refused_while_users_are_on_the_reserve(st):
    st.w.away = RuntimeError("DUMMY away")
    with pytest.raises(RuntimeError):
        st.bk._wait_start(REPORT)
    assert st.key(_wait.WAIT_KEY) is None


def test_after_a_refused_lock_the_hello_commits_as_before(st):
    st.bk._wait_start(REPORT)
    was = st.key(_wait.WAIT_KEY)
    other = sqlite3.connect(st.db, timeout=0.05, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(sqlite3.OperationalError):
            st.bk._wait_hello(1)
    finally:
        other.execute("ROLLBACK")
        other.close()
    assert st.key(_wait.WAIT_KEY) == was, "снятое без замка"
    assert st.bk._wait_hello(1).slot == 1
    assert "1" not in json.loads(st.key(_wait.WAIT_KEY) or "{}")["slots"]


# ── вопрос, выпуск копии, запуск, маркеры ────────────────────────────────────

def test_the_question_file_is_private_and_lives_an_hour(st):
    st.bk.stash("aaaaaaaaaaaa", b"DUMMY", {"line": "same"}, "")
    d = Backups.stash_dir(st.ports.setup.backup_dir())
    assert oct((d / "pending-aaaaaaaaaaaa.bin").stat().st_mode & 0o777) == "0o600"
    assert st.bk.stashed("aaaaaaaaaaaa")["plan"] == {"line": "same"}
    st.bk.stash("bbbbbbbbbbbb", b"DUMMY", {}, "")
    assert st.bk.stashed("aaaaaaaaaaaa") is None
    import os
    import time
    old = time.time() - _restore.RESTORE_STASH_TTL - 5
    os.utime(d / "pending-bbbbbbbbbbbb.bin", (old, old))
    assert st.bk.stashed("bbbbbbbbbbbb") is None and not (d / "pending-bbbbbbbbbbbb.bin").exists()


def test_the_same_release_needs_no_network_and_a_refusal_is_the_release_class(st):
    assert st.bk.prepare_release({"release": {"kind": "same"}}) == "" and not st.w.calls
    st.w.release_plan = {"kind": "up", "error": "DUMMY", "release": None}
    with pytest.raises(ReleaseDown):
        st.bk.prepare_release({"release": {"kind": "up", "version": "4.9.0", "digest": "sha256:DUMMY"}})
    assert ("fetch",) not in st.w.calls
    st.w.release_plan = {"kind": "up", "error": "", "release": object()}
    assert st.bk.prepare_release({"release": {"kind": "up"}}) == "/nonexistent/DUMMY-release.tgz"


def test_restore_runs_outside_with_the_previous_command(st):
    Backups.launch(st.host, st.ports.setup.base_dir(), "/nonexistent/DUMMY.tgz.enc", "/nonexistent/DUMMY-rel.tgz")
    [(what, argv, prefix)] = st.w.calls
    assert argv == ("bash", str(st.root / "base" / "awg-bot.sh"), "restore", "--yes", "--release",
                    "/nonexistent/DUMMY-rel.tgz", "/nonexistent/DUMMY.tgz.enc") and prefix == "awg-bot-restore"


def test_the_markers_are_read_once(st):
    data = st.ports.setup.data_dir()
    (data / _restore.RESTORE_PRUNE).write_text("")
    assert Backups.done_pending(st.files, data) is True and Backups.done_pending(st.files, data) is False
    (data / _restore.RESTORE_FAILED).write_text('{"failed": "DUMMY"}', encoding="utf-8")
    assert Backups.failed_pop(st.files, data) == {"failed": "DUMMY"} and Backups.failed_pop(st.files, data) == {}
    (data / _restore.RESTORE_DONE).write_text('{"created_at": "x"}', encoding="utf-8")
    assert Backups.done_pop(st.files, data) == {"created_at": "x"} and Backups.done_pop(st.files, data) is None


# ── осмотр копии из чата ─────────────────────────────────────────────────────

def test_an_open_file_and_a_foreign_one_are_told_apart(st):
    assert st.bk._inspect_dict(b"\x1f\x8bDUMMY", "awg-bot-backup-main-x.tgz")["error"] == _inspect.OPEN_REFUSAL
    assert st.bk._inspect_dict(b"DUMMY", "notes.txt")["error"] == _inspect.NOT_BACKUP
    assert st.bk._inspect_dict(MAGIC + b"R" + b"\0" * 32, "x.tgz.enc")["error"] == _inspect.RANDOM_KEY
    assert st.bk._inspect_dict(MAGIC + b"?", "x.tgz.enc")["error"] == _inspect.NOT_BACKUP


def test_a_copy_without_the_phrase_here_and_with_another_are_refused_before_the_label(st):
    blob = st.bk.p.crypt.encrypt(b"{}", {"passphrase": PHRASE})
    first = st.bk._inspect_dict(blob, "x.tgz.enc")
    st.bk.phrase_set("DUMMY-another-phrase")
    second = st.bk._inspect_dict(blob, "x.tgz.enc")
    assert first["ok"] is False and second["ok"] is False and first["error"] != second["error"]
    assert not [c for c in st.w.calls if c[0] == "release_plan"]


def test_without_the_phrase_there_is_no_copy_at_all(st):
    with pytest.raises(BackupKeyMissing):
        st.bk._make_paths()
    assert not (st.root / "backups").exists() or not list((st.root / "backups").iterdir())
