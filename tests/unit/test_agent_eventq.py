"""Модуль notify.eventq (`awgbot/agent/notify/eventq/`): очередь событий агента глазами терминала.

- договор: каждая операция переносима проводом, аргументы не по форме — отказ кодека; все три —
  администратору и только с терминала (`cli`);
- последние события: по порядку выпуска, с исходом доставки и простой формой шаблона, без полей
  события; область; страница вглубь по номеру — без пропусков и повторов; пустая очередь;
- ждущие: только администратору — событие пользователю ждущим администратора не считается;
  строка, чей срок вышел, не ждёт; первые `PAGE` и сколько ещё;
- подтверждение: ровно названные строки, которые ждут администратора, — доставлены подписчиком
  `cli`, с действием «после доставки» и той же строкой журнала доставки, что у бота; чужие и уже
  подтверждённые — пропущены;
- событие без шаблона и событие не по каталогу — запасной строкой с именем.

Цена ошибки: поля события в ответе — имена и адреса уходят мимо шаблона в терминал и в журнал
повтора; событие пользователя, подтверждённое терминалом сервера, — пользователь его не получит;
подтверждение без действия «после доставки» — уведомление повторяется вечно; страница вглубь с
пропуском — `--last N` сводки молча теряет события.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.agent.access.policy import ADMINS, POLICY
from awgbot.agent.kernel import tables
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Events, To
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.notify.eventq import model as m
from awgbot.agent.notify.eventq.ops import EventQ
from awgbot.proto import events as ev
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import kind_of, ops_of
from awgbot.render import events as render

pytestmark = pytest.mark.unit

SHOW_TZ = timezone(timedelta(hours=5))
T0 = datetime(2026, 11, 12, 12, 0, 0, tzinfo=SHOW_TZ)
MISSED = {"month": "2026-10", "has_gateways": False}


class World:
    def __init__(self, path, *, strict: bool = True, after=None) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_services(self.kernel.conn())
        self.t = T0
        clock = Clock(now=lambda: self.t)
        self.events = Events(self.kernel, clock=clock, strict=strict)
        self.told: list[str] = []
        self.events.on_ack("backups.missed_told",
                           after or (lambda e: self.told.append(str(e.fields["month"]))))
        self.q = EventQ(self.events, clock=clock)

    def missed(self, month: str = "2026-10") -> int:
        [seq] = self.events.emit(ev.evt_backup_missed, "", {**MISSED, "month": month})
        return seq

    def state(self, seq: int) -> tuple[str, str]:
        row = self.kernel.conn().execute("SELECT state, acked_by FROM ev_outbox WHERE seq = ?", (seq,)).fetchone()
        return str(row[0]), str(row[1])


@pytest.fixture
def w(tmp_path):
    world = World(tmp_path / "k.db")
    yield world
    world.kernel.close()


def _ops() -> dict:
    return {f"notify.eventq.{name}": fn for name, fn in ops_of(eventq_api.Api, "notify.eventq").items()}


# ── договор ──────────────────────────────────────────────────────────────────

def test_reads_and_the_one_act_are_the_terminal_administrators():
    ops = _ops()
    assert {name: kind_of(fn) for name, fn in ops.items()} == {
        "notify.eventq.recent": "read", "notify.eventq.pending": "read", "notify.eventq.ack": "act"}
    for name in ops:
        rule = POLICY[name]
        assert rule.roles == ADMINS and rule.via == frozenset({"cli"}) and not rule.anyone and not rule.unclaimed


def test_the_operations_go_over_the_wire_both_ways(w):
    seqs = [w.missed("2026-09"), w.missed("2026-10")]
    recent = MethodCodec(_ops()["notify.eventq.recent"], owner="notify.eventq")
    got = w.q.recent(5, "backup", 0)
    assert recent.decode_result(recent.encode_result(got)) == got
    assert recent.decode_params(recent.encode_params({"last": 7, "area": "gateway", "before": 3})) == {
        "last": 7, "area": "gateway", "before": 3}
    pending = MethodCodec(_ops()["notify.eventq.pending"], owner="notify.eventq")
    waiting = w.q.pending()
    assert pending.decode_result(pending.encode_result(waiting)) == waiting
    ack = MethodCodec(_ops()["notify.eventq.ack"], owner="notify.eventq")
    assert ack.decode_params(ack.encode_params({"seqs": seqs})) == {"seqs": seqs}


@pytest.mark.parametrize("op, params", [
    ("notify.eventq.recent", {"last": 0}),
    ("notify.eventq.recent", {"last": m.PAGE + 1}),
    ("notify.eventq.recent", {"before": -1}),
    ("notify.eventq.pending", {"area": "x" * 33}),
    ("notify.eventq.ack", {"seqs": []}),
    ("notify.eventq.ack", {"seqs": [0]}),
    ("notify.eventq.ack", {"seqs": list(range(1, m.PAGE + 2))}),
])
def test_arguments_out_of_form_are_refused(op, params):
    with pytest.raises(ApiError):
        MethodCodec(_ops()[op], owner="notify.eventq").decode_params(params)


def test_an_entry_carries_the_text_of_the_template_and_no_fields(w):
    seq = w.missed()
    [got] = w.q.recent()
    want = render.find(ev.evt_backup_missed, "", "admin").plain(MISSED, SHOW_TZ)
    assert (got.seq, got.name, got.role, got.pid, got.urgency, got.state, got.by, got.mailed) == (
        seq, ev.evt_backup_missed, "admin", 0, "normal", "new", "", False)
    assert got.text == want and got.at == "2026-11-12T10:00:00+03:00"
    assert "fields" not in {f for f in m.Entry.__dataclass_fields__}


# ── последние ────────────────────────────────────────────────────────────────

def test_an_empty_queue_has_no_events(w):
    assert w.q.recent() == [] and w.q.pending() == m.Waiting(items=(), more=0)


def test_the_last_events_are_in_order_and_an_area_keeps_only_its_own(w):
    first = w.missed("2026-09")
    [other] = w.events.emit(ev.evt_reserveSwitch_user_moved, "plain", {}, to=[To("user", 7)])
    last = w.missed("2026-10")
    assert [e.seq for e in w.q.recent(20)] == [first, other, last]
    assert [e.seq for e in w.q.recent(2)] == [other, last]
    assert [e.seq for e in w.q.recent(20, "backup")] == [first, last]
    assert w.q.recent(20, "gateway") == []


def test_an_area_out_of_the_catalog_is_refused(w):
    for call in (lambda: w.q.recent(5, "nosuch"), lambda: w.q.pending("nosuch")):
        with pytest.raises(ApiError) as e:
            call()
        assert e.value.name == "failed" and e.value.data == {"why": "area"}


def test_pages_deeper_by_number_lose_and_repeat_nothing(w):
    seqs = [w.missed(f"2025-{n:02d}") for n in range(1, 13)] + [w.missed(f"2026-{n:02d}") for n in range(1, 11)]
    got: list[int] = []
    before = 0
    while True:
        page = w.q.recent(3, "", before)
        got = [e.seq for e in page] + got
        if len(page) < 3:
            break
        before = page[0].seq
    assert got == seqs


def test_the_outcome_names_who_delivered_and_the_mail(w):
    acked, mailed = w.missed("2026-09"), w.missed("2026-10")
    assert w.events.ack("telegram", acked)
    with w.kernel.tx() as cur:
        cur.execute("UPDATE ev_outbox SET mailed = ? WHERE seq = ?", ("2026-11-12T10:05:00+03:00", mailed))
    by = {e.seq: (e.state, e.by, e.mailed) for e in w.q.recent()}
    assert by == {acked: ("acked", "telegram", False), mailed: ("new", "", True)}


def test_a_row_whose_life_is_over_is_expired_and_no_longer_waits(w):
    [seq] = w.events.emit(ev.evt_backup_refused, "", {"reason": "DUMMY"})
    assert [e.seq for e in w.q.pending().items] == [seq]
    w.t = T0 + timedelta(days=1)
    [got] = w.q.recent()
    assert got.state == "expired" and w.q.pending().items == ()
    assert w.q.ack([seq]) == 0 and w.state(seq) == ("new", ""), "истёкшее подтверждено как доставленное"


# ── ждущие ───────────────────────────────────────────────────────────────────

def test_an_event_of_another_role_is_not_waiting_for_the_administrator(w):
    [user] = w.events.emit(ev.evt_reserveSwitch_user_moved, "plain", {}, to=[To("user", 7)])
    mine = w.missed()
    assert [e.seq for e in w.q.pending().items] == [mine]
    assert w.q.ack([user]) == 0 and w.state(user) == ("new", ""), "событие пользователя подтвердил терминал"


def test_more_than_a_page_waits_after_the_first_page(w):
    months = [f"20{y:02d}-{mo:02d}" for y in range(20, 26) for mo in range(1, 13)][:m.PAGE + 3]
    seqs = [w.missed(month) for month in months]
    got = w.q.pending()
    assert [e.seq for e in got.items] == seqs[:m.PAGE] and got.more == 3
    assert [e.seq for e in w.q.pending("backup").items] == seqs[:m.PAGE] and w.q.pending("gateway").items == ()


# ── подтверждение ────────────────────────────────────────────────────────────

def test_ack_delivers_the_named_rows_by_the_terminal_with_the_after_ack_action(w, caplog):
    a, b, c = w.missed("2026-08"), w.missed("2026-09"), w.missed("2026-10")
    caplog.set_level(logging.INFO, logger="awgbot.kernel.events")
    assert w.q.ack([a, c, a]) == 2
    assert w.state(a) == ("acked", "cli") and w.state(c) == ("acked", "cli") and w.state(b) == ("new", "")
    assert w.told == ["2026-08", "2026-10"]
    lines = [r.getMessage() for r in caplog.records if r.name == "awgbot.kernel.events"]
    assert f"{ev.evt_backup_missed} → admin: доставлено (cli)" in lines
    assert w.q.ack([a]) == 0 and w.told == ["2026-08", "2026-10"], "второе подтверждение исполнило действие снова"


def test_a_failing_after_ack_action_leaves_the_row_waiting(tmp_path):
    def boom(e) -> None:
        raise RuntimeError("DUMMY")
    world = World(tmp_path / "k.db", after=boom)
    try:
        seq = world.missed()
        with pytest.raises(RuntimeError):
            world.q.ack([seq])
        assert world.state(seq) == ("new", "")
    finally:
        world.kernel.close()


# ── запасная строка ──────────────────────────────────────────────────────────

def test_an_event_without_a_template_is_shown_by_the_fallback(w, monkeypatch):
    w.missed()
    monkeypatch.setattr(render, "find", lambda kind, variant, role: None)
    [got] = w.q.recent()
    assert got.text == render.plain(render.fallback(ev.evt_backup_missed))
    assert w.q.pending().items[0].text == got.text


def test_an_event_out_of_the_catalog_is_shown_by_the_fallback(tmp_path):
    world = World(tmp_path / "k.db", strict=False)
    try:
        [seq] = world.events.emit("evt_health_no_such_fact", "", {"secret": "DUMMY"})
        [got] = world.q.pending().items
        assert got.seq == seq and got.text == render.plain(render.fallback("evt_health_no_such_fact"))
        assert "DUMMY" not in got.text
    finally:
        world.kernel.close()


def test_a_failing_template_is_shown_by_the_fallback(w, monkeypatch):
    w.missed()

    class _Broken:
        def plain(self, fields, tz):
            raise KeyError("DUMMY")
    monkeypatch.setattr(render, "find", lambda kind, variant, role: _Broken())
    [got] = w.q.recent()
    assert got.text == render.plain(render.fallback(ev.evt_backup_missed))
