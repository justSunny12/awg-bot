"""Операции договора модуля копий над настоящим прежним слоем и на сокете агента: копия
кнопкой → осмотр → подготовка → запуск идут теми же портами, что прежний путь; флаг
«восстановление запущено» — тот же, что у обработчика в чате; коды отказов правила приёма и
перехода на выпуск — от настоящих слов; на сокете модуль есть, чтение раздела открыто
администратору, действия копий и операции своего процесса закрыты; фраза не попадает ни в
журнал действий, ни в запись повтора под ключом.

Цена ошибки: флаг подготовки не тот, что у кнопки в чате, — два восстановления сразу; слова
отказа перехода сменились, а сверка осталась прежней — край получает «внутреннюю ошибку»
вместо причины; копия снимается с терминала мимо доводки прежнего слоя; фраза в журнале или
в таблице исходов — она лежит в базе, которая едет в каждую копию.
"""
from __future__ import annotations

import io
import json
import logging
import os
import tarfile

import pytest

from awgbot.agent import serve
from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups import model as bm
from awgbot.common import config as cfg
from awgbot.domain.services import agentports_backups
from awgbot.proto.codec import MethodCodec
from awgbot.proto.dispatch import Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request
from awgbot.proto.ops import ops_of

pytestmark = pytest.mark.unit

PHRASE = "DUMMY-phrase-of-the-copies"
ROOT = "cli:root"
OPS = ops_of(backups_api.Api, "backups")


@pytest.fixture()
def real(services, monkeypatch):
    from awgbot.infra import awg
    monkeypatch.setattr(cfg, "DB_PATH", services.db.path)
    monkeypatch.setattr(awg, "read_local", lambda p: (_ for _ in ()).throw(awg.AwgError("DUMMY")))
    services.backup_set_passphrase(PHRASE)
    return services


def _fd(path) -> int:
    return os.open(path, os.O_RDONLY)


def _why(call) -> dict:
    with pytest.raises(ApiError) as e:
        call()
    assert e.value.name == "failed", e.value
    return dict(e.value.data)


# ── весь путь на настоящем слое ──────────────────────────────────────────────

def test_a_copy_goes_from_the_button_to_a_started_restore(real, monkeypatch):
    from awgbot.domain.selfupdate import marks
    from awgbot.domain import updinstall as install
    bk = real.agent.backups
    made = bk.make()
    path = cfg.BACKUP_DIR / made.names[0]
    insp = bk.inspect(_fd(path), made.names[0])
    mc = MethodCodec(OPS["inspect"], owner="backups")
    assert mc.decode_result(mc.encode_result(insp)) == insp
    assert insp.plan.line in ("same", "clean") and insp.plan.release is not None
    assert real.restore_stashed(insp.fp) is not None, "кнопка прежнего слоя не видит отложенную копию"
    spawned = []
    monkeypatch.setattr(marks, "install_busy", lambda: False)
    monkeypatch.setattr(install, "restore", lambda copy, release, version: spawned.append((copy, release, version)))
    prepared = bk.restore_prepare(insp.fp)
    assert prepared.created_at == insp.created_at and not getattr(real, "_restore_running", False)
    bk.restore_start(insp.fp)
    [(copy, release, version)] = spawned
    assert copy == str(cfg.BACKUP_DIR / "restore-pending.tgz.enc") and release == "" and version == ""
    assert real._restore_running is True and real.restore_stashed(insp.fp) is None


def test_the_chat_restore_flag_and_the_install_lock_refuse_the_preparation(real, monkeypatch):
    from awgbot.domain.selfupdate import marks
    bk = real.agent.backups
    made = bk.make()
    insp = bk.inspect(_fd(cfg.BACKUP_DIR / made.names[0]), "")
    real._restore_running = True                                   # кнопка в чате уже готовит восстановление
    assert _why(lambda: bk.restore_prepare(insp.fp)) == {"why": bm.RUNNING}
    real._restore_running = False
    monkeypatch.setattr(marks, "install_busy", lambda: True)
    assert _why(lambda: bk.restore_prepare(insp.fp)) == {"why": bm.INSTALL_BUSY}


# ── коды отказов от настоящих слов ───────────────────────────────────────────

def _copy(services, meta: dict, env: str = "") -> int:
    from awgbot.util import secrets_util
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        def add(name: str, raw: bytes) -> None:
            ti = tarfile.TarInfo(name)
            ti.size = len(raw)
            tar.addfile(ti, io.BytesIO(raw))
        add("state/backup-meta.json", json.dumps(meta).encode())
        if env:
            add("state/env", env.encode())
        add("state/bot.db", services.db_snapshot_bytes(services.db.path))
    blob = secrets_util.encrypt(buf.getvalue(), passphrase=PHRASE)
    r, w = os.pipe()
    os.write(w, blob)
    os.close(w)
    return r


def _meta(**kw) -> dict:
    from awgbot.agent.backups import _accept
    from awgbot.infra import awglock
    step, rev = _accept.code_base()
    m = {"schema": 3, "role": "main", "created_at": "2026-11-01T10:00:00+03:00", "version": cfg.INSTALLED_VERSION,
         "awg_gen": awglock.generation(), "db_line": "", "db_step": step, "db_rev": rev, "gateways": []}
    m.update(kw)
    return m


@pytest.mark.parametrize("meta, env, why", [
    ({"role": "gw"}, "", bm.GW_COPY),
    ({"schema": 1, "version": "3.4.0"}, "", bm.TOO_OLD),
    ({}, "ADMIN_ID=4242\n", bm.OTHER_ADMIN),
    ({"version": "9.9.9"}, "", bm.NOT_RELEASE),
])
def test_the_real_words_of_a_refusal_come_back_as_its_code(real, meta, env, why):
    data = _why(lambda: real.agent.backups.inspect(_copy(real, _meta(**meta), env), "x.tgz.enc"))
    assert data["why"] == why, data
    assert PHRASE not in repr(data)


def _words():
    from awgbot.domain.notices import fleet as notes_
    v = "4.9.1"
    return [(notes_.restore_not_release(v), bm.NOT_RELEASE, {}), (notes_.restore_github_down(v), bm.GITHUB_DOWN, {}),
            (notes_.restore_no_release(v), bm.NO_RELEASE, {}), (notes_.restore_other_digest(v), bm.OTHER_DIGEST, {}),
            (notes_.restore_meta_bad(v), bm.META_BAD, {}), (notes_.restore_fetch_failed(v), bm.FETCH_FAILED, {}),
            (notes_.restore_up_requires(v, "4.5.0"), bm.UP_REQUIRES, {"requires": "4.5.0"}),
            (notes_.restore_other_generation(v, 1, 2), bm.OTHER_GENERATION, {"generation": 1, "here": 2})]


@pytest.mark.parametrize("i", range(8))
def test_every_release_refusal_is_known_by_the_words_the_plan_writes(i):
    text, code, data = _words()[i]
    assert agentports_backups.release_why(text, "4.9.1") == (code, data)


def test_words_of_another_version_or_unknown_words_have_no_code():
    from awgbot.domain.notices import fleet as notes_
    assert agentports_backups.release_why(notes_.restore_github_down("4.9.2"), "4.9.1") is None
    assert agentports_backups.release_why("DUMMY", "4.9.1") is None


# ── порты над прежним слоем ──────────────────────────────────────────────────

def test_the_reserve_refusal_is_the_previous_one_in_data(real, monkeypatch):
    from awgbot.agent.kernel.transit import ServiceError
    monkeypatch.setattr(real, "reserve_paired", lambda: True)
    monkeypatch.setattr(real, "reserve_peer_name", lambda: "DUMMY")
    monkeypatch.setattr(real, "reserve_away", lambda: False)
    monkeypatch.setattr(real, "reserve_in", lambda: "serving")
    report = bm.RestoreMerge(line="same", empty=False, created_at="", slots=[], lost=[])
    assert _why(lambda: real.agent.backups.restore_wait_start(report)) == {"why": bm.HOSTING, "peer": "DUMMY"}
    monkeypatch.setattr(real, "reserve_away", lambda: True)
    assert _why(lambda: real.agent.backups.restore_wait_start(report)) == {"why": bm.AWAY, "peer": "DUMMY"}
    with pytest.raises(ServiceError):
        real.restore_wait_start({"slots": []})                     # прежний слой — прежним отказом


def test_the_mail_of_a_copy_goes_the_scheduler_s_way(services, monkeypatch):
    sent = []
    monkeypatch.setattr(services, "backup_caption", lambda due=None: f"DUMMY-caption-{bool(due)}")
    monkeypatch.setattr(services, "email_send_backup", lambda paths, caption="": sent.append((paths, caption)))
    hooks = agentports_backups.ports(services).hooks
    hooks.mail_copy(["/nonexistent/a"], None)
    hooks.mail_copy(["/nonexistent/b"], {"at": "x"})
    assert sent == [(["/nonexistent/a"], "DUMMY-caption-False"), (["/nonexistent/b"], "DUMMY-caption-True")]
    assert hooks.running() is False
    hooks.running_set(True)
    assert services._restore_running is True and hooks.running() is True


def test_the_planned_moment_and_the_bot_of_a_slot_are_read_where_the_old_layer_reads_them(services, monkeypatch):
    from awgbot.runtime import scheduler as pkg
    asked = []
    monkeypatch.setattr(pkg, "planned_moment_passed", lambda day, hour: asked.append((day, hour)) or False)
    monkeypatch.setattr(services, "_wait_bot", lambda slot: {"username": "DUMMY_bot"} if slot == 1 else {})
    p = agentports_backups.ports(services)
    assert p.setup.planned_passed() is False and asked == [(1, 12)]
    assert p.slots.bot(1) == "DUMMY_bot" and p.slots.bot(2) == ""


# ── сокет агента ─────────────────────────────────────────────────────────────

def _ask(d, method: str, params: dict | None = None, *, idem: str | None = None):
    s = Session("cli")
    s.part, s.greeted = "cli", True
    return d.handle(s, Request(method, params or {}, Meta(ROOT, idem=idem), 1))[0]


def test_the_module_is_on_the_socket_and_its_section_reads_in_contract_types(real):
    real.ensure_admin_client()
    d = serve.dispatcher(real.agent)
    assert "backups" in {name for name, _api, _impl in serve.modules(real.agent)}
    got = _ask(d, "backups.state")
    assert got.error is None, got
    state = MethodCodec(OPS["state"], owner="backups").decode_result(got.result)
    assert isinstance(state, bm.BackupsState) and state.encryption is True
    assert "cli" in d.ops["backups.open"].clients


@pytest.mark.parametrize("op, params", [
    ("backups.make", {}), ("backups.phrase_set", {"phrase": PHRASE}), ("backups.merge_return",
     {"cur": "/DUMMY/a.db", "base": "/DUMMY/b.db", "rep": "/DUMMY/c.db", "no_delete": False}),
    ("backups.event_tick", {}), ("backups.restore_start", {"fp": "aaaaaaaaaaaa"}),
])
def test_the_acts_of_the_copies_are_closed_on_the_wire(real, op, params):
    real.ensure_admin_client()
    got = _ask(serve.dispatcher(real.agent), op, params, idem="k-closed")
    assert got.error is not None and got.error.name == "unknown_op", got
    assert op not in serve.ACTS


def test_the_phrase_stays_out_of_the_action_log_and_the_kept_outcome(real, monkeypatch, caplog):
    """Даже открытая с провода (здесь — только тестом), операция фразы не оставляет её ни в
    строке журнала действий, ни в записи повтора под ключом, ни в журнале процесса."""
    caplog.set_level(logging.DEBUG)
    real.ensure_admin_client()
    monkeypatch.setattr(serve, "ACTS", serve.ACTS | {"backups.phrase_set"})
    d = serve.dispatcher(real.agent)
    other = "DUMMY-another-phrase-for-the-wire"
    first = _ask(d, "backups.phrase_set", {"phrase": other}, idem="k-phrase")
    again = _ask(d, "backups.phrase_set", {"phrase": other}, idem="k-phrase")
    short = _ask(d, "backups.phrase_set", {"phrase": "DUMMY"}, idem="k-short")
    assert first.error is None and again.error is None and real.backup_enc_kwargs() == {"passphrase": other}
    assert short.error is not None and dict(short.error.data) == {"why": bm.SHORT}
    with real.agent.kernel.tx() as cur:
        logged = [tuple(r) for r in cur.execute("SELECT * FROM action_log")]
        kept = [tuple(r) for r in cur.execute("SELECT * FROM kernel_idem")]
    assert [r for r in logged if "backups.phrase_set" in r], "действие не в журнале"
    seen = repr(logged) + repr(kept) + caplog.text
    assert other not in seen and "DUMMY\"" not in repr(kept), seen
