"""Очередь событий ядра — устойчивость: отказ действия одной строки не стопорит пачку исходов, неушедшее
письмо не пишет в базу на каждом повторе, такт без вышедших строк не берёт замок записи, длинный ключ
нити различает нити и снимается тем ключом, что получил подписчик.

Цена ошибки: одна строка с упавшим действием возвращает подписчику всю пачку, хвост доставляется
повторно каждым кругом без предела; при лежащей почте каждая ждущая строка стоит два коммита и
побудку тактов в минуту; две нити с общим началом адреса склеиваются у подписчика, и снять строку
полученным ключом нечем.
"""
from __future__ import annotations

import logging
import threading

import pytest

from awgbot.agent.kernel.events import Ack
from awgbot.agent.kernel.errors import WriteHeld
from awgbot.agent.kernel.events.outbox import Outbox
from awgbot.agent.kernel.events.queue import KEY_MAX, fold_key
from awgbot.proto import events_load
from awgbot.proto.eventq import To
from tests5.kit import FakeClock, kernel_db

from . import _make

CATALOG = '''
[evt_health_told]
owner = "agent.health"
audience = ["admin"]
ttl = "none"
after_ack = "health.told"
[evt_health_told.fields]
n = "int"

[evt_health_gone]
owner = "agent.health"
audience = ["admin"]
ttl = "none"
after_fail = "health.gone"
[evt_health_gone.fields]
n = "int"

[evt_health_alarm]
owner = "agent.health"
audience = ["admin"]
urgency = "critical"
ttl = "none"
thread = "health_link:{n}"
dedup = "alarm:{n}"
escalate = "mail:15m"
mail_now = true
[evt_health_alarm.fields]
n = "int"

[evt_health_short]
owner = "agent.health"
audience = ["admin"]
ttl = "2h"

[evt_health_list]
owner = "agent.health"
audience = ["admin"]
ttl = "none"
thread = "health_list:{url}"
live = "list:{url}"
[evt_health_list.fields]
url = "str"
'''

TG = "telegram"
ADMIN = To("admin")


class World:
    def __init__(self, tmp_path) -> None:
        self.kernel = kernel_db(tmp_path / "a.db")
        self.clock = FakeClock()
        self.q = self.queue()
        self.ev = self.q.emitter
        self.letters: list[int] = []
        self.ok = False

    def queue(self):
        return _make.queue(self.kernel, self.clock.clock, catalog=events_load.parse_all(CATALOG),
                           owner="notify.eventq")

    def alert(self, text: str, queued_at: str) -> bool:
        self.letters.append(1)
        return self.ok

    def state(self, seq: int) -> str:
        found = [r for r in self.q.recent(500) if r.seq == seq]
        assert found, f"строки {seq} нет"
        return found[0].state


@pytest.fixture
def w(tmp_path):
    world = World(tmp_path)
    yield world
    world.kernel.close()


# ── отказ действия «после исхода» ────────────────────────────────────────────

def test_a_failing_action_of_one_row_does_not_stop_the_batch(w):
    ran: list[int] = []
    seqs = [w.ev.emit("evt_health_told", "", {"n": n})[0] for n in (1, 2, 3)]

    def told(row) -> None:
        if row.seq == seqs[1]:
            raise RuntimeError("DUMMY")
        ran.append(row.seq)

    w.q.on_ack("health.told", Ack(told))
    assert w.q.settle(TG, seqs, "delivered") == 3, "ответ не счёт принятых строк"
    assert [w.state(s) for s in seqs] == ["acked", "acked", "acked"], "хвост пачки после упавшей строки не обработан"
    assert ran == [seqs[0], seqs[2]]


def test_a_failing_action_after_an_undeliverable_outcome_does_not_stop_the_batch(w):
    seqs = [w.ev.emit("evt_health_gone", "", {"n": n})[0] for n in (1, 2)]

    def gone(row) -> None:
        if row.seq == seqs[0]:
            raise RuntimeError("DUMMY")

    w.q.on_ack("health.gone", Ack(gone))
    assert w.q.settle(TG, seqs, "failed_other") == 2
    assert [w.state(s) for s in seqs] == ["failed", "failed"]


def test_a_row_whose_action_fails_is_accepted_at_once_and_a_repeat_of_the_subscriber_changes_nothing(w):
    calls: list[int] = []

    def flaky(row) -> None:
        calls.append(row.seq)
        raise RuntimeError("DUMMY")

    w.q.on_ack("health.told", Ack(flaky))
    seq, = w.ev.emit("evt_health_told", "", {"n": 1})
    assert w.q.settle(TG, [seq], "delivered") == 1 and w.state(seq) == "acked", "исход не принят из-за действия"
    assert w.q.settle(TG, [seq], "delivered") == 0 and len(calls) == 1, "повтор подписчика снова позвал действие"


def test_settle_inside_an_open_transaction_is_refused_and_accepts_nothing(w):
    seq, = w.ev.emit("evt_health_told", "", {"n": 1})
    with w.kernel.tx():
        with pytest.raises(RuntimeError):
            w.q.settle(TG, [seq], "delivered")
    assert w.state(seq) == "new"


def test_a_kernel_refusal_inside_the_action_goes_out_and_is_not_a_row_failure(w):
    def held(row) -> None:
        raise WriteHeld()

    w.q.on_ack("health.told", Ack(held))
    seq, = w.ev.emit("evt_health_told", "", {"n": 1})
    with pytest.raises(WriteHeld):
        w.q.settle(TG, [seq], "delivered")
    assert w.state(seq) == "new", "подтверждение не откатано с отказом ядра"


# ── письмо ───────────────────────────────────────────────────────────────────

def _writes(statements: list[str]) -> list[str]:
    return [s for s in statements if s.lstrip().upper().startswith(("UPDATE", "BEGIN", "DELETE", "INSERT"))]


def _alarms(w, count: int) -> list[int]:
    seqs = [w.ev.emit("evt_health_alarm", "", {"n": n})[0] for n in range(1, count + 1)]
    w.clock.shift(minutes=20)
    return seqs


def test_an_unsent_letter_costs_no_commits_on_repeated_ticks(w):
    w.q.mail_by(w)
    _alarms(w, 3)
    before = w.kernel.commits
    for _ in range(12):                                  # по письму за такт, с отступом: очередь доходит до каждого
        assert w.q.escalate() == 0
    first = w.kernel.commits - before
    tried = len(w.letters)
    assert tried > 3 and first <= 3, f"первые попытки трёх писем — {first} коммитов"
    tick = w.kernel.commits
    seen: list[str] = []
    w.kernel.conn().set_trace_callback(seen.append)
    try:
        for _ in range(12):
            assert w.q.escalate() == 0
    finally:
        w.kernel.conn().set_trace_callback(None)
    assert len(w.letters) > tried, "неушедшее письмо не повторялось тактом"
    assert w.kernel.commits == tick, f"повторы неушедших писем — {w.kernel.commits - tick} коммитов"
    assert _writes(seen) == [], f"повторы неушедших писем берут замок записи: {_writes(seen)}"


def test_a_letter_that_did_not_go_goes_on_a_later_tick_once(w):
    w.q.mail_by(w)
    seq, = _alarms(w, 1)
    assert w.q.escalate() == 0
    w.ok = True
    assert w.q.escalate() == 1
    row, = w.q.pending()
    assert row.seq == seq and row.mailed, "ушедшее письмо не отмечено"
    assert w.q.escalate() == 0 and len(w.letters) == 2, "письмо ушло дважды"


def test_the_next_life_of_the_process_repeats_a_letter_the_previous_one_held(w):
    w.q.mail_by(w)
    seq, = _alarms(w, 1)
    w.q.escalate()
    nxt = w.queue()
    nxt.mail_by(w)
    w.ok = True
    assert nxt.escalate() == 1, "занятие прежней жизни процесса не снято"
    assert [r.mailed != "" for r in nxt.pending() if r.seq == seq] == [True]


def _mark_fails_once(monkeypatch) -> None:
    real = Outbox.mail_done
    left = {"n": 1}

    def once(self, seq: int, claim: str, now: str) -> None:
        if left["n"]:
            left["n"] -= 1
            raise RuntimeError("DUMMY")
        real(self, seq, claim, now)
    monkeypatch.setattr(Outbox, "mail_done", once)


def test_a_letter_whose_mark_was_not_written_is_not_sent_again_by_the_tick(w, monkeypatch):
    _mark_fails_once(monkeypatch)
    w.q.mail_by(w)
    w.ok = True
    seq, = _alarms(w, 1)
    with pytest.raises(RuntimeError):
        w.q.escalate()
    assert w.q.escalate() == 0
    row, = w.q.pending()
    assert row.seq == seq and row.mailed, "отметка ушедшего письма не дописана"
    assert len(w.letters) == 1, "письмо ушло дважды"


def test_a_letter_whose_mark_was_not_written_is_not_sent_again_by_a_channel_failure(w, monkeypatch):
    _mark_fails_once(monkeypatch)
    w.q.mail_by(w)
    w.ok = True
    seq, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    with pytest.raises(RuntimeError):
        w.q.settle(TG, [seq], "failed_network")
    assert w.q.settle(TG, [seq], "failed_network") == 1
    assert len(w.letters) == 1, "письмо ушло дважды"
    assert [r.mailed != "" for r in w.q.pending()] == [True], "отметка ушедшего письма не дописана"


def test_the_mark_of_a_sent_letter_is_written_by_the_next_tick_after_the_row_stopped_waiting(w, monkeypatch):
    _mark_fails_once(monkeypatch)
    w.q.mail_by(w)
    w.ok = True
    seq, = _alarms(w, 1)
    with pytest.raises(RuntimeError):
        w.q.escalate()
    assert w.q.settle(TG, [seq], "delivered") == 1
    w.q.escalate()
    assert [r.mailed != "" for r in w.q.recent(10) if r.seq == seq] == [True], "ушедшее письмо осталось без отметки"
    assert len(w.letters) == 1


def test_a_claim_left_on_a_row_that_no_longer_waits_costs_the_next_life_nothing(w, caplog):
    w.q.mail_by(w)
    seq, = _alarms(w, 1)
    w.q.escalate()                                 # письмо не ушло — занятие осталось
    assert w.q.settle(TG, [seq], "delivered") == 1
    nxt = w.queue()
    nxt.mail_by(w)
    seen: list[str] = []
    w.kernel.conn().set_trace_callback(seen.append)
    try:
        with caplog.at_level(logging.INFO, logger="awgbot.kernel.events"):
            nxt.escalate()
    finally:
        w.kernel.conn().set_trace_callback(None)
    assert _writes(seen) == [], f"старт снимает занятие строки, которая не ждёт: {_writes(seen)}"
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_a_letter_held_by_the_previous_life_is_repeated_without_a_warning(w, caplog):
    w.q.mail_by(w)
    _alarms(w, 1)
    w.q.escalate()
    nxt = w.queue()
    nxt.mail_by(w)
    with caplog.at_level(logging.INFO, logger="awgbot.kernel.events"):
        nxt.escalate()
    assert len(w.letters) == 2, "занятие прежней жизни не снято"
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_two_threads_of_the_process_do_not_send_one_letter_twice(w):
    entered, go = threading.Event(), threading.Event()

    class Slow:
        def alert(self, text: str, queued_at: str) -> bool:
            w.letters.append(1)
            entered.set()
            go.wait(5)
            return True

    w.q.mail_by(Slow())
    seq, = _alarms(w, 1)
    tick = threading.Thread(target=w.q.escalate)
    tick.start()
    assert entered.wait(5), "такт писем не дошёл до почтальона"
    assert w.q.settle(TG, [seq], "failed_network") == 1
    go.set()
    tick.join(5)
    assert len(w.letters) == 1, "одно письмо отправлено двумя потоками"


def test_a_tick_with_nothing_past_its_lifetime_takes_no_write_lock(w):
    w.ev.emit("evt_health_short")
    w.q.escalate()                                 # первый такт жизни снимает занятия прежней — не этот случай
    seen: list[str] = []
    w.kernel.conn().set_trace_callback(seen.append)
    try:
        w.q.escalate()
    finally:
        w.kernel.conn().set_trace_callback(None)
    assert _writes(seen) == [], f"такт без вышедших строк пишет: {_writes(seen)}"
    w.clock.shift(hours=3)
    w.q.escalate()
    assert [r.state for r in w.q.recent(10)] == ["expired"], "вышедшее по сроку не снято"


# ── длинный ключ нити ────────────────────────────────────────────────────────

def _url(tail: str) -> str:
    return "https://example.org/" + "a" * 150 + tail


def test_long_thread_keys_stay_apart_within_the_limit_and_take_off_by_the_key_handed_out(w):
    one, = w.ev.emit("evt_health_list", "", {"url": _url("/one")})
    two, = w.ev.emit("evt_health_list", "", {"url": _url("/two")})
    rows = {r.seq: r for r in w.q.pending()}
    assert set(rows) == {one, two}, "вторая нить заместила первую"
    keys = [rows[one].thread, rows[two].thread, rows[one].live, rows[two].live]
    assert all(len(k) <= KEY_MAX for k in keys), "ключ длиннее предела договора подписчика"
    assert len(set(keys)) == 4, "ключи разных нитей совпали"
    assert w.q.withdraw(rows[one].thread, ADMIN) == 1, "строку не снять ключом, полученным подписчиком"
    assert w.q.withdraw("health_list:" + _url("/two"), ADMIN) == 1, "модуль не снимает нить своим ключом"
    assert w.q.pending() == ()


def test_a_short_key_is_kept_as_is_and_a_folded_one_folds_to_itself(w):
    seq, = w.ev.emit("evt_health_list", "", {"url": "https://example.org/x"})
    row, = w.q.pending()
    assert row.seq == seq and row.thread == "health_list:https://example.org/x"
    long = "k" * 400
    assert fold_key(fold_key(long)) == fold_key(long) and fold_key(long)[:100] == long[:100]


# ── чтения под замком записи идут индексом ───────────────────────────────────

def test_the_reads_of_a_repeat_key_and_a_once_key_go_by_their_partial_indexes(w):
    """Ключ повтора шлюза, «один раз» и счёт потолка источника читаются под замком записи на каждый приём и выпуск: без индекса — вся
    таблица. Частичный индекс берётся, только если условие его повторено в запросе буквально — сверяется план
    исполненного запроса, и только имя индекса в нём. Допущение: план снимается с текста из трассировки, где
    значения подставлены литералами, а исполняется запрос с параметрами; сегодня планы равны. SQLite оставляет за
    будущими версиями право выводить условие частичного индекса из литерала (`src = 1` → `src != 0`) — тогда
    сторож позеленеет и на запросе без условия, а запрос с параметрами останется полным просмотром."""
    box = Outbox(w.kernel)
    conn = w.kernel.conn()
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    try:
        box.known(1, "7:a")
        box.said("evt_health_alarm", "alarm:1", To("admin"), "2026-01-01T00:00:00+00:00", 1)
        box.held(1, "2026-01-01T00:00:00+00:00", "2025-12-31T23:00:00+00:00")
    finally:
        conn.set_trace_callback(None)
    reads = [q for q in seen if q.lstrip().upper().startswith("SELECT")]
    assert len(reads) == 3, reads
    plans = [" ".join(str(r[-1]) for r in conn.execute("EXPLAIN QUERY PLAN " + q)) for q in reads]
    assert "ev_outbox_src" in plans[0], f"ключ повтора читается без индекса: {plans[0]}"
    assert "ev_outbox_dedup" in plans[1], f"«один раз» читается без индекса: {plans[1]}"
    assert "ev_outbox_src" in plans[2], f"счёт потолка источника читается без индекса: {plans[2]}"
