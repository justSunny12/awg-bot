"""Действие владельца по исходу, которое отказало: исход принят, действие — долгом строки; такт писем повторяет его
до удачи; долг держит «один раз», переживает уборку и перезапуск.

Цена ошибки: прочитанное сообщение висит непрочитанным и уходит письмом «не подтверждено»; владелец так и не узнаёт,
что сказано («тревога взведена», «метка отката снята»), — тревога повторяется кругом; сообщение приходит дважды.
"""
from __future__ import annotations

import logging
from typing import Callable

import pytest

from awgbot.agent.kernel.errors import WriteBusy
from awgbot.agent.kernel.events import Ack
from awgbot.agent.kernel.events import queue as queue_mod
from awgbot.proto import events_load
from tests5.kit import FakeClock, kernel_db

from . import _make
from .test_events_queue import TG

CATALOG = '''
[evt_health_told]
owner = "agent.health"
audience = ["admin"]
ttl = "none"
dedup = "told:{n}"
after_ack = "health.told"
[evt_health_told.fields]
n = "int"

[evt_health_lost]
owner = "agent.health"
audience = ["admin"]
ttl = "none"
after_fail = "health.lost"
[evt_health_lost.fields]
n = "int"

[evt_health_alarm]
owner = "agent.health"
audience = ["admin"]
urgency = "critical"
ttl = "none"
escalate = "mail:15m"

[evt_health_brief]
owner = "agent.health"
audience = ["admin"]
ttl = "2h"
'''

OTHER = '''
[evt_health_note]
owner = "agent.health"
audience = ["admin"]
ttl = "none"
'''


class Action:
    """Действие владельца: строки из `bad` отказывают ошибкой `err`, пока их там держит тест; `peek` видит
    очередь в момент действия."""

    def __init__(self) -> None:
        self.ran: list[int] = []
        self.bad: set[int] = set()
        self.err: Exception = RuntimeError("DUMMY")
        self.peek: Callable[[], None] | None = None

    def __call__(self, row) -> None:
        self.ran.append(row.seq)
        if self.peek is not None:
            self.peek()
        if row.seq in self.bad:
            raise self.err


class Stand:
    def __init__(self, tmp_path) -> None:
        self.kernel = kernel_db(tmp_path / "a.db")
        self.clock = FakeClock()
        self.q = _make.queue(self.kernel, self.clock.clock, catalog=events_load.parse_all(CATALOG))
        self.ev = self.q.emitter

    def on(self, name: str) -> Action:
        act = Action()
        self.q.on_ack(name, Ack(act))
        return act

    def owed(self) -> list[int]:
        return [int(r[0]) for r in self.kernel.conn().execute("SELECT seq FROM ev_outbox WHERE owed = 1 ORDER BY seq")]

    def rows(self) -> dict[int, str]:
        return {r.seq: r.state for r in self.q.recent(500)}


@pytest.fixture
def o(tmp_path):
    stand = Stand(tmp_path)
    yield stand
    stand.kernel.close()


def _owe(o: Stand, act: Action, n: int = 1) -> int:
    seq, = o.ev.emit("evt_health_told", "", {"n": n})
    act.bad.add(seq)
    assert o.q.settle(TG, [seq], "delivered") == 1, "исход не принят, когда отказало только действие"
    return seq


def test_a_failed_action_is_a_debt_and_the_outcome_stands(o):
    act = o.on("health.told")
    seq = _owe(o, act)
    assert o.rows()[seq] == "acked" and o.q.waiting(TG)[0] == () and o.owed() == [seq]
    o.q.escalate()
    assert act.ran == [seq, seq] and o.owed() == [seq], "такт писем не повторил действие"
    act.bad.clear()
    o.q.escalate()
    assert act.ran == [seq] * 3 and o.owed() == [], "исполненное действие не закрыло долг"
    o.q.escalate()
    assert act.ran == [seq] * 3, "закрытый долг исполнен ещё раз"


def test_in_a_batch_one_failed_action_does_not_hold_the_others(o):
    act = o.on("health.told")
    seqs = [o.ev.emit("evt_health_told", "", {"n": i})[0] for i in range(3)]
    act.bad.add(seqs[1])
    assert o.q.settle(TG, seqs, "delivered") == 3
    assert o.owed() == [seqs[1]] and set(o.rows().values()) == {"acked"}


def test_a_debt_holds_the_once_key(o):
    act = o.on("health.told")
    _owe(o, act)
    assert o.ev.emit("evt_health_told", "", {"n": 1}) == (), "за строкой долг, а такое же выпущено"
    act.bad.clear()
    o.q.escalate()
    assert len(o.ev.emit("evt_health_told", "", {"n": 1})) == 1, "закрытый долг держит ключ"


def test_the_purge_leaves_a_row_with_a_debt(o):
    act = o.on("health.told")
    seq = _owe(o, act)
    o.clock.shift(days=queue_mod.KEEP_DAYS + 1)
    o.q.purge()
    assert seq in o.rows(), "уборка сняла строку с долгом"
    act.bad.clear()
    o.q.escalate()
    o.q.purge()
    assert seq not in o.rows(), "строка с закрытым долгом не убрана"


def test_a_debt_outlives_a_restart(o):
    act = o.on("health.told")
    seq = _owe(o, act)
    again = _make.queue(o.kernel, o.clock.clock, catalog=events_load.parse_all(CATALOG))
    ran: list[int] = []
    again.on_ack("health.told", Ack(lambda row: ran.append(row.seq)))
    again.escalate()
    assert ran == [seq] and o.owed() == [], "долг не закрыт первым тактом новой жизни процесса"


def test_an_undeliverable_row_whose_action_failed_is_failed_with_a_debt(o):
    act = o.on("health.lost")
    seq, = o.ev.emit("evt_health_lost", "", {"n": 1})
    act.bad.add(seq)
    assert o.q.settle(TG, [seq], "failed_other") == 1
    assert o.rows()[seq] == "failed" and o.owed() == [seq]
    act.bad.clear()
    o.q.escalate()
    assert o.owed() == [] and act.ran == [seq, seq]


def test_a_debt_of_a_row_whose_record_is_gone_is_closed_with_a_log_line(o, caplog):
    act = o.on("health.told")
    seq = _owe(o, act)
    later = _make.queue(o.kernel, o.clock.clock, catalog=events_load.parse_all(OTHER))
    with caplog.at_level(logging.WARNING, logger="awgbot.kernel.events"):
        later.escalate()
    assert o.owed() == [] and act.ran == [seq], "долг без записи не закрыт или действие позвано"
    assert any(str(seq) in r.getMessage() for r in caplog.records), "долг закрыт молча"


def test_a_debt_whose_action_finds_the_lock_busy_does_not_cut_the_tick_and_goes_after_the_letters(o):
    letters: list[str] = []

    class Mailer:
        def alert(self, text: str, queued_at: str, nobot: bool) -> bool:
            letters.append(queued_at)
            return True
    o.q.mail_by(Mailer())
    act = o.on("health.told")
    seq = _owe(o, act)
    alarm, = o.ev.emit("evt_health_alarm")
    brief, = o.ev.emit("evt_health_brief")
    o.clock.shift(hours=3)
    seen: list[tuple[int, str]] = []
    act.peek = lambda: seen.append((len(letters), o.rows()[brief]))
    act.err = WriteBusy()
    assert o.q.escalate() == 1, "письмо по сроку не ушло: отказ долга оборвал такт"
    assert letters and o.rows()[brief] == "expired" and o.rows()[alarm] == "new"
    assert seen == [(1, "expired")], "долг исполнен раньше писем и снятия вышедших"
    assert o.owed() == [seq], "долг закрыт, хотя действие не исполнилось"


def _tries(o: Stand, act: Action, ticks: int) -> list[int]:
    tried = []
    for tick in range(1, ticks + 1):
        before = len(act.ran)
        o.q.escalate()
        if len(act.ran) > before:
            tried.append(tick)
    return tried


def test_a_failing_debt_is_retried_after_1_2_4_ticks_at_most_15_minutes_apart_and_anew_after_a_restart(o):
    act = o.on("health.told")
    seq = _owe(o, act)
    assert _tries(o, act, 8) == [1, 2, 4, 8], "повтор отказывающего долга — без отступа"
    assert _tries(o, act, 3) == [], "отступ после четвёртого отказа короче восьми тактов"
    o.clock.shift(minutes=15)
    assert _tries(o, act, 1) == [1], "отступ дольше 15 минут"
    again = _make.queue(o.kernel, o.clock.clock, catalog=events_load.parse_all(CATALOG))
    ran: list[int] = []
    again.on_ack("health.told", Ack(lambda row: ran.append(row.seq)))
    again.escalate()
    assert ran == [seq] and o.owed() == [], "новая жизнь процесса унаследовала отступ"
