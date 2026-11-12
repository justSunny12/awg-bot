"""Такты копий через модуль агента на настоящем прежнем слое: планировщик зовёт
`monthly` и `event_tick`, доставляет файл в чат сам и закрывает доставку операцией
`copy_delivered`; подпись копии по событию — прежней функцией с той же отметкой;
отказ почты — та же строка журнала планировщика; новые операции своего процесса с
провода закрыты; шлюз без бота назван в факте ожидания.

Цена ошибки: подпись копии по событию без причины или с другой причиной — человек не
знает, после чего снята копия; строка об отказе почты пропала из журнала — копия ушла
в чат «молча» мимо выбранной почты; закрытие доставки открыто с провода — чужая рука
закрывает месяц без копии.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta

import pytest

from awgbot.agent import serve
from awgbot.agent.backups import _events
from awgbot.common import config
from awgbot.proto.dispatch import Session
from awgbot.proto import events as ev
from awgbot.proto.frame import Meta, Request
from awgbot.util import timeutil
from tests import eventkit

pytestmark = pytest.mark.integration

PHRASE = "DUMMY-phrase-of-the-copies"
NOW = datetime(2026, 11, 12, 12, 0, 0, tzinfo=config.TZ)


@pytest.fixture()
def frozen(monkeypatch):
    monkeypatch.setattr(timeutil, "now", lambda: NOW)


class _Docs:
    def __init__(self) -> None:
        self.sent: list[tuple[int, object, str | None]] = []

    async def send_document(self, chat, doc, caption=None, **kw):
        self.sent.append((chat, doc, caption))


def test_an_event_copy_goes_with_the_caption_of_its_own_mark(services, frozen, monkeypatch, tmp_path):
    from awgbot.bot import links
    from awgbot.runtime import scheduler as sch
    services.backup_set_passphrase(PHRASE)
    f = tmp_path / "awg-bot-backup-main-x.tgz.enc"
    f.write_bytes(b"DUMMY")
    due = {"at": timeutil.to_iso(NOW - timedelta(seconds=700)),
           "why": [{"kind": "rekey", "name": "DUMMY", "label": "DUMMY", "slot": 3}, {"kind": "host"}]}
    monkeypatch.setattr(services, "backup_event_take", lambda: due)
    monkeypatch.setattr(services, "backup_event_paths", lambda d: [str(f)])
    done: list[str] = []
    monkeypatch.setattr(services, "backup_event_done", lambda at: done.append(at))
    bot = _Docs()
    assert asyncio.run(sch.event_backup(services, bot)) is True
    [(chat, _doc, caption)] = bot.sent
    assert chat == config.ADMIN_ID and caption == links.mark_new(services.backup_caption(due))
    assert done == [due["at"]]


def test_a_monthly_copy_the_mail_did_not_take_goes_to_the_chat_with_the_same_log_line(services, frozen, monkeypatch,
                                                                                     tmp_path, caplog):
    from awgbot.runtime import scheduler as sch
    services.backup_set_passphrase(PHRASE)
    services.db.set_state("last_backup", "2000-01")
    f = tmp_path / "awg-bot-backup-main-x.tgz.enc"
    f.write_bytes(b"DUMMY")
    monkeypatch.setattr(services, "make_backup", lambda: [str(f)])
    monkeypatch.setattr(services, "backup_channel", lambda: "email")
    boom = RuntimeError("DUMMY-smtp")

    def refuse(paths, caption=""):
        raise boom
    monkeypatch.setattr(services, "email_send_backup", refuse)
    bot = _Docs()
    caplog.set_level(logging.WARNING, logger="awgbot.scheduler")
    asyncio.run(sch.monthly_backup(services, bot, "backup"))
    assert len(bot.sent) == 1 and services.db.get_state("last_backup") == NOW.strftime("%Y-%m")
    [rec] = [r for r in caplog.records if r.name == "awgbot.scheduler" and r.args and r.args[-1] is boom]
    assert rec.levelno == logging.WARNING and rec.args[0] == "backup"


def test_a_missed_monthly_copy_is_told_once_a_month(services, frozen):
    """Событие — одно на месяц; «сказано» ставит доставка, а не выпуск."""
    from awgbot.runtime import scheduler as sch
    services.db.set_state("last_backup", "2000-01")
    asyncio.run(sch.monthly_backup(services, None, "backup"))
    asyncio.run(sch.monthly_backup(services, None, "backup"))
    [missed] = eventkit.queued(services)
    assert (missed.kind, missed.role, missed.fields["month"]) == (ev.evt_backup_missed, "admin", NOW.strftime("%Y-%m"))
    assert not services.db.get_state(_events.NOKEY_KEY)
    assert eventkit.ack(services, missed)
    assert services.db.get_state(_events.NOKEY_KEY) == NOW.strftime("%Y-%m")
    asyncio.run(sch.monthly_backup(services, None, "backup"))
    assert eventkit.queued(services) == []


def test_a_missed_copy_whose_notice_did_not_go_is_told_again(services, frozen):
    """Уведомление не ушло — «сказано» не ставится: событие ждёт в очереди и уйдёт следующим тактом
    интерфейса, второго за месяц не появляется."""
    from awgbot.runtime import scheduler as sch
    services.db.set_state("last_backup", "2000-01")
    asyncio.run(sch.monthly_backup(services, None, "backup"))
    [missed] = eventkit.queued(services, ev.evt_backup_missed)
    assert eventkit.ack(services, missed, "failed_network")
    assert not services.db.get_state(_events.NOKEY_KEY)
    asyncio.run(sch.monthly_backup(services, None, "backup"))
    assert eventkit.queued(services) == [missed]


# ── сокет агента ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("op, params", [
    ("backups.copy_delivered", {"made_at": "2026-11-12T12:00:00+03:00"}),
    ("backups.missed_told", {"month": "2026-11"}),
])
def test_the_closing_of_the_ticks_is_closed_on_the_wire(services, op, params):
    services.ensure_admin_client()
    d = serve.dispatcher(services.agent)
    s = Session("cli")
    s.part, s.greeted = "cli", True
    got = d.handle(s, Request(op, params, Meta("cli:root", idem="k-closed"), 1))[0]
    assert got.error is not None and got.error.name == "unknown_op", got
    assert op not in serve.ACTS


# ── ожидание шлюзов: шлюз без бота ───────────────────────────────────────────

@pytest.mark.parametrize("no_bot", [True, False])
def test_the_late_gateway_without_a_bot_is_named_by_the_same_rule_as_the_notice(services, frozen, monkeypatch,
                                                                                 no_bot):
    """Признак — тем же правилом, что вариант уведомления прежнего слоя (`_wait_no_bot`)."""
    from types import SimpleNamespace
    from awgbot.agent.backups import _wait
    from awgbot.agent.backups import model as bm
    bk = services.agent.backups
    gw = SimpleNamespace(id=1, label="")
    monkeypatch.setattr(services.db, "gateway", lambda slot: gw if slot == 1 else None)
    monkeypatch.setattr(services, "_gw_name", lambda g: "DUMMY")
    monkeypatch.setattr(services, "gateway_no_bot", lambda slot: no_bot)
    monkeypatch.setattr(services, "gw_bot_identity", lambda slot: {})
    merge = bm.RestoreMerge(line="same", empty=False, created_at="", lost=[],
                            slots=[bm.SlotPlan(slot=1, case="same", name="DUMMY")])
    assert bk.restore_wait_start(merge) == []
    assert json.loads(services.db.get_state(_wait.WAIT_KEY) or "{}").get("slots"), "ожидание не началось"
    monkeypatch.setattr(timeutil, "now", lambda: NOW + timedelta(days=1))
    [late] = bk.restore_wait_tick()
    assert late.kind == "not_back" and late.no_bot is no_bot is services._wait_no_bot(1)
