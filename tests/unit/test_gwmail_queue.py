"""Очередь неушедших писем шлюза без бота (runtime/gwmail.py) переживает перезапуск.

Очередь — один ключ состояния шлюза: пишется при постановке, снятии, вытеснении
и сроке; новая `Mailbox` поднимает её и досылает на такте монитора; тот же текст,
пересобранный после перезапуска, второй раз не встаёт, а его подтверждение
прикрепляется к поднятой записи. Пределы: число записей, длина текста, срок
записи. Отказ записи состояния доставку не срывает. Серверу ключ не едет. Тема
письма шлюза без бота — с причиной «шлюз без бота».

Цена ошибки: итог обновления или отказ применения документа, потерянный
перезапуском, — администратор шлюза без бота о них не узнаёт вовсе; запись,
вставшая дважды, — два одинаковых письма; очередь без предела — ключ растёт без
конца на шлюзе, долго живущем без выхода; ключ в копии настроек или в снимке —
доставка этого хоста уезжает серверу и возвращается чужой.
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta

import pytest

from awgbot.common import alertmail, config
from awgbot.runtime import gwmail
from awgbot.util import timeutil
from tests.unit.test_gwmail import ADMIN, _note, _Svc

pytestmark = pytest.mark.unit


class _MailSvc(_Svc):
    """Ящик, который запоминает и причину письма."""

    def __init__(self) -> None:
        super().__init__()
        self.whys: list[str] = []

    def email_send_alert(self, text: str, *, why: str = "", queued: str = "") -> None:
        super().email_send_alert(text)
        self.whys.append(why)


@pytest.fixture(autouse=True)
def _admin(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_ID", ADMIN)


@pytest.fixture()
def svc():
    return _MailSvc()


def _rows(svc) -> list[dict]:
    raw = svc.db.kv.get(gwmail.QUEUE_KEY)
    return json.loads(raw) if raw else []


def _warned(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "awgbot.gwmail" and r.levelno == logging.WARNING]


def _restart(svc) -> gwmail.Mailbox:
    """Новый процесс над тем же состоянием: память прежнего не переходит."""
    return gwmail.Mailbox(svc)


# ── состояние пишется ────────────────────────────────────────────────────────

async def test_a_held_mail_is_written_and_its_removal_too(svc):
    box = gwmail.Mailbox(svc)
    svc.egress = None
    await box.deliver([_note("DUMMY-alert")])
    rows = _rows(svc)
    assert [(r["text"], r["kind"]) for r in rows] == [("DUMMY-alert", "evt_gateway_link.down")], rows
    assert timeutil.parse_iso(rows[0]["at"]) <= timeutil.now(), "момент постановки не записан"
    svc.egress = 3.0
    await box.resend()
    assert svc.sent == ["DUMMY-alert"] and _rows(svc) == [], "ушедшее письмо осталось в состоянии"


async def test_eviction_is_written(svc):
    box = gwmail.Mailbox(svc)
    svc.egress = None
    await box.deliver([_note(f"DUMMY-{i:03d}") for i in range(gwmail.KEEP + 1)])
    texts = [r["text"] for r in _rows(svc)]
    assert texts == [f"DUMMY-{i:03d}" for i in range(1, gwmail.KEEP + 1)], "вытеснение не дошло до состояния"


async def test_a_removed_mailbox_empties_the_written_queue(svc):
    box = gwmail.Mailbox(svc)
    svc.egress = None
    await box.deliver([_note("DUMMY-a")])
    svc.box = False
    await box.resend()
    assert _rows(svc) == [] and box.pending() == 0


async def test_a_mail_that_went_at_once_writes_nothing(svc):
    await gwmail.Mailbox(svc).deliver([_note("DUMMY-alert"), _note("DUMMY-plain", critical=False)])
    assert gwmail.QUEUE_KEY not in svc.db.kv, "очередь записана без неушедших писем"


# ── перезапуск ───────────────────────────────────────────────────────────────

async def test_a_new_mailbox_lifts_the_queue_and_sends_it_on_the_tick(svc):
    svc.egress = None
    await gwmail.Mailbox(svc).deliver([_note("DUMMY-a", kind="evt_update", variant="done"), _note("DUMMY-b")])
    box = _restart(svc)
    assert box.pending() == 2 and svc.sent == []
    svc.egress = 3.0
    await box.resend()
    assert svc.sent == ["DUMMY-a", "DUMMY-b"], "порядок или состав поднятой очереди"
    assert box.pending() == 0 and _rows(svc) == []


async def test_the_same_text_rebuilt_after_a_restart_is_not_queued_twice_and_is_confirmed(svc):
    svc.egress = None
    await gwmail.Mailbox(svc).deliver([_note("DUMMY-alert")])
    box, got = _restart(svc), []
    await box.deliver([_note("DUMMY-alert", confirmed=got)])
    assert box.pending() == 1 and len(_rows(svc)) == 1 and got == []
    svc.egress = 3.0
    await box.resend()
    assert svc.sent == ["DUMMY-alert"], "одно письмо ушло дважды"
    assert got == ["DUMMY-alert"], "подтверждение пересобранного текста не прикрепилось к поднятой записи"


async def test_confirmations_are_not_written(svc):
    svc.egress = None
    await gwmail.Mailbox(svc).deliver([_note("DUMMY-alert", confirmed=[])])
    assert set(_rows(svc)[0]) == {"text", "kind", "at"}


async def test_garbage_in_the_key_starts_an_empty_queue(svc, caplog):
    caplog.set_level(logging.WARNING, logger="awgbot.gwmail")
    svc.db.kv[gwmail.QUEUE_KEY] = "{not json"
    assert gwmail.Mailbox(svc).pending() == 0 and len(_warned(caplog)) == 1
    svc.db.kv[gwmail.QUEUE_KEY] = json.dumps([{"text": ""}, "x", {"kind": "k"}, {"text": "DUMMY-ok", "at": timeutil.now_iso()}])
    assert gwmail.Mailbox(svc).pending() == 1


async def test_an_unreadable_state_starts_an_empty_queue_and_delivery_goes_on(svc):
    def boom(key):
        raise OSError("DUMMY db")
    svc.db.get_state = boom
    box, got = gwmail.Mailbox(svc), []
    await box.deliver([_note("DUMMY-alert", confirmed=got)])
    assert svc.sent == ["DUMMY-alert"] and got == ["DUMMY-alert"]


# ── пределы ──────────────────────────────────────────────────────────────────

async def test_a_long_text_is_cut_when_queued_with_a_journal_line(svc, caplog):
    caplog.set_level(logging.WARNING, logger="awgbot.gwmail")
    text = "DUMMY-long " + "z" * (gwmail.TEXT_MAX * 2)
    box = gwmail.Mailbox(svc)
    svc.egress = None
    await box.deliver([_note(text)])
    rows = _rows(svc)
    assert len(rows) == 1 and rows[0]["text"] == text[:gwmail.TEXT_MAX]
    assert any("DUMMY-long" in ln for ln in _warned(caplog)), "обрезка без строки журнала"
    await box.deliver([_note(text)])
    await _restart(svc).deliver([_note(text)])
    assert len(_rows(svc)) == 1, "пересобранный длинный текст встал второй раз"


async def test_a_queue_longer_than_the_limit_is_cut_on_load(svc):
    now = timeutil.now_iso()
    svc.db.kv[gwmail.QUEUE_KEY] = json.dumps(
        [{"text": f"DUMMY-{i:03d}", "kind": "", "at": now} for i in range(gwmail.KEEP + 3)])
    box = gwmail.Mailbox(svc)
    assert box.pending() == gwmail.KEEP and [r["text"] for r in _rows(svc)][0] == "DUMMY-003"


async def test_a_record_past_its_age_is_dropped_on_load_with_a_journal_line(svc, caplog):
    caplog.set_level(logging.WARNING, logger="awgbot.gwmail")
    old = timeutil.to_iso(timeutil.now() - timedelta(seconds=gwmail.MAX_AGE_S + 60))
    fresh = timeutil.now_iso()
    svc.db.kv[gwmail.QUEUE_KEY] = json.dumps([
        {"text": "DUMMY-old", "kind": "evt_update.done", "at": old},
        {"text": "DUMMY-noat", "kind": "", "at": ""},
        {"text": "DUMMY-fresh", "kind": "", "at": fresh}])
    box = gwmail.Mailbox(svc)
    assert box.pending() == 1 and [r["text"] for r in _rows(svc)] == ["DUMMY-fresh"]
    warned = _warned(caplog)
    assert any("DUMMY-old" in ln and "evt_update.done" in ln for ln in warned), warned


async def test_a_record_past_its_age_is_dropped_on_the_tick(svc, caplog, monkeypatch):
    caplog.set_level(logging.WARNING, logger="awgbot.gwmail")
    box = gwmail.Mailbox(svc)
    svc.egress = None
    await box.deliver([_note("DUMMY-alert")])
    later = timeutil.now() + timedelta(seconds=gwmail.MAX_AGE_S + 60)
    monkeypatch.setattr(timeutil, "now", lambda: later)
    svc.egress = 3.0
    await box.resend()
    assert svc.sent == [] and box.pending() == 0 and _rows(svc) == []
    assert any("DUMMY-alert" in ln for ln in _warned(caplog))


# ── отказ записи ─────────────────────────────────────────────────────────────

async def test_a_failed_state_write_does_not_stop_delivery(svc, caplog):
    caplog.set_level(logging.WARNING, logger="awgbot.gwmail")

    def boom(key, value):
        raise OSError("DUMMY disk full")
    svc.db.set_state = boom
    box, got = gwmail.Mailbox(svc), []
    svc.egress = None
    await box.deliver([_note("DUMMY-alert", confirmed=got)])
    assert box.pending() == 1 and any("DUMMY disk full" in ln for ln in _warned(caplog))
    svc.egress = 3.0
    await box.resend()
    assert svc.sent == ["DUMMY-alert"] and got == ["DUMMY-alert"] and box.pending() == 0


# ── тема письма ──────────────────────────────────────────────────────────────

async def test_the_mail_goes_with_the_no_bot_reason(svc):
    box = gwmail.Mailbox(svc)
    await box.deliver([_note("DUMMY-now")])
    svc.egress = None
    await box.deliver([_note("DUMMY-later")])
    svc.egress = 3.0
    await box.resend()
    assert svc.whys == [alertmail.WHY_GW_NOBOT] * 2


# ── серверу не едет ──────────────────────────────────────────────────────────

def test_the_queue_key_goes_neither_into_the_keep_block_nor_into_the_snapshot(tmp_path, monkeypatch):
    from awgbot.domain.gateway import GatewayServices
    from awgbot.infra import gwguard
    from awgbot.infra.db import Database
    from awgbot.proto import owners
    from tests.unit import test_gwsnapshot as snap

    rec = owners.load().find_state(gwmail.QUEUE_KEY)
    assert rec is not None and rec.table == "st_gw" and rec.owner == "agent.gw"
    monkeypatch.setattr(gwguard, "FW_ENV", str(tmp_path / "firewall.env"))
    monkeypatch.setattr(gwguard, "script_status", lambda: {"GW_STATUS": "confirmed"})
    db = Database(str(tmp_path / "gw.db"))
    db.init_schema()
    try:
        s = GatewayServices(db)
        s._guard_info = snap._Pi(tmp_path, monkeypatch).info()
        db.set_state(gwmail.QUEUE_KEY, json.dumps([{"text": "DUMMY-queued", "kind": "", "at": timeutil.now_iso()}]))
        assert gwmail.Mailbox(s).pending() == 1, "очередь не поднялась на настоящем состоянии шлюза"
        snap._no_network(monkeypatch)
        out = json.dumps([s.keep_collect(), s.gw_snapshot()], ensure_ascii=False, default=str)
        assert "DUMMY-queued" not in out and gwmail.QUEUE_KEY not in out
    finally:
        db.close()
