"""Правила строки очереди: «один раз» — пока такое же ждёт, повтор тревоги не перевыпускается, отбой по нити, строка
не по каталогу, нить напоминания о переезде, кольцо сигналов.

Цена ошибки: тревога, которую такт повторяет, не уходит письмом никогда; «один раз» помнит ключ сроком уборки;
отбой одному адресату оставляет «истекла» у другого; событие с изъяном у установки без интерфейса ждёт вечно;
строка убранной записи подтверждается без пометки и рисуется не своим шаблоном; напоминания о переезде копятся.
"""
from __future__ import annotations

import pytest

from awgbot.proto import events_load
from awgbot.proto.eventq import To
from tests5.kit import FakeClock, kernel_db

from . import _make
from .test_events_queue import TG

CATALOG = '''
[evt_health_once]
owner = "agent.health"
audience = ["admin"]
ttl = "2h"
thread = "once:{n}"
dedup = "once:{n}"
[evt_health_once.fields]
n = "int"

[evt_health_alarm]
owner = "agent.health"
audience = ["admin", "user"]
urgency = "critical"
ttl = "none"
thread = "link:{n}"
dedup = "alarm:{n}"
[evt_health_alarm.fields]
n = "int"

[evt_health_note]
owner = "agent.health"
audience = ["admin", "user"]
ttl = "none"
thread = "link:{n}"
[evt_health_note.fields]
n = "int"

[evt_health_up]
owner = "agent.health"
audience = ["admin", "user"]
ttl = "none"
thread = "link:{n}"
clears = true
[evt_health_up.fields]
n = "int"

[evt_health_pair]
owner = "agent.health"
variants = ["a", "b"]
audience = ["admin"]
ttl = "none"

[sig_health_changed]
owner = "agent.health"
[sig_health_changed.fields]
keys = "list<str>"
'''

# каталог той же очереди после выпуска, где запись убрана, а у другой снят вариант
SMALLER = '''
[evt_health_pair]
owner = "agent.health"
variants = ["a"]
audience = ["admin"]
ttl = "none"
'''


class Stand:
    """Очередь над временной базой; `text` — каталог теста, `None` — каталог поставки."""

    def __init__(self, tmp_path, text: str | None = CATALOG, *, strict: bool = True) -> None:
        self.kernel = kernel_db(tmp_path / "a.db")
        self.clock = FakeClock()
        self.q = _make.queue(self.kernel, self.clock.clock, strict=strict,
                             catalog=None if text is None else events_load.parse_all(text))
        self.ev = self.q.emitter
        self.letters: list[str] = []

    def alert(self, text: str, queued_at: str) -> bool:
        self.letters.append(queued_at)
        return True

    def state(self, seq: int) -> str:
        return {r.seq: r.state for r in self.q.recent(500)}[seq]

    def seqs(self) -> list[int]:
        return [r.seq for r in self.q.waiting(TG, digest=False)[0]]


@pytest.fixture
def s(tmp_path):
    stand = Stand(tmp_path)
    yield stand
    stand.kernel.close()


@pytest.fixture
def shipped(tmp_path):
    stand = Stand(tmp_path, None)
    yield stand
    stand.kernel.close()


def test_an_alarm_of_the_catalog_repeated_each_minute_is_one_row_and_one_letter(shipped):
    """Такт повторяет тревогу, пока она не доставлена: ждёт первая строка, письмо по сроку уходит от её момента."""
    shipped.q.mail_by(shipped)
    got: list[int] = []
    for _ in range(40):
        got += shipped.ev.emit("evt_health_resource_high", "cpu", {"value": 95, "threshold": 80})
        shipped.q.escalate()
        shipped.clock.shift(minutes=1)
    assert len(got) == 1 and len(shipped.q.recent(500)) == 1, "повтор тревоги перевыпущен"
    assert len(shipped.letters) == 1, "тревога, которую такт повторяет, не ушла письмом по сроку"


def test_once_holds_only_while_the_same_waits(s):
    first, = s.ev.emit("evt_health_once", "", {"n": 1})
    assert s.ev.emit("evt_health_once", "", {"n": 1}) == (), "такое же ждёт — выпущено второе"
    assert len(s.ev.emit("evt_health_once", "", {"n": 2})) == 1, "другой ключ не выпущен"
    assert s.q.settle(TG, [first], "delivered") == 1
    taken, = s.ev.emit("evt_health_once", "", {"n": 1})          # доставленная ключ отпускает
    assert s.ev.withdraw("once:1") == 1
    lapsed, = s.ev.emit("evt_health_once", "", {"n": 1})         # снятая — тоже
    s.clock.shift(hours=2, minutes=1)
    assert s.state(lapsed) == "new"
    expired, = s.ev.emit("evt_health_once", "", {"n": 1})        # срок вышел, такт ещё не снял — не держит
    s.clock.shift(hours=2, minutes=1)
    s.q.escalate()
    assert s.state(expired) == "expired"
    assert len(s.ev.emit("evt_health_once", "", {"n": 1})) == 1, "истёкшая держит ключ"
    assert s.state(taken) == "replaced"


def test_an_all_clear_to_one_takes_off_the_waiting_rows_of_its_thread_for_everyone(s):
    adm, usr = s.ev.emit("evt_health_note", "", {"n": 1}, to=[To("admin"), To("user", 5)])
    up, = s.ev.emit("evt_health_up", "", {"n": 1}, to=[To("admin")])
    assert (s.state(adm), s.state(usr)) == ("replaced", "replaced"), "отбой снял нить только у своего адресата"
    assert s.seqs() == [up]


def test_a_fresh_calm_word_to_one_leaves_the_row_of_another(s):
    adm, usr = s.ev.emit("evt_health_note", "", {"n": 1}, to=[To("admin"), To("user", 5)])
    fresh, = s.ev.emit("evt_health_note", "", {"n": 1}, to=[To("admin")])
    assert (s.state(adm), s.state(usr), s.state(fresh)) == ("replaced", "new", "new")


def test_an_urgent_row_still_goes_only_by_the_all_clear(s):
    alarm, = s.ev.emit("evt_health_alarm", "", {"n": 1})
    s.ev.emit("evt_health_note", "", {"n": 1})
    assert s.state(alarm) == "new", "срочное вытеснено несрочным"
    s.ev.emit("evt_health_up", "", {"n": 1}, to=[To("user", 5)])
    assert s.state(alarm) == "replaced", "отбой нити другому адресату не снял срочное"


def test_a_flawed_event_waits_without_an_own_channel_too(tmp_path):
    stand = Stand(tmp_path, strict=False)
    try:
        stand.q.own_channel_by(lambda: False)
        seq, = stand.ev.emit("evt_health_nosuch", "", {})
        assert stand.state(seq) == "new" and [r.seq for r in stand.q.pending()] == [seq], \
            "событие с изъяном не ждёт подписчика без своего канала"
    finally:
        stand.kernel.close()


def test_a_row_whose_record_or_variant_left_the_catalog_goes_flawed_and_is_settled(s):
    gone, = s.ev.emit("evt_health_once", "", {"n": 1})
    other, = s.ev.emit("evt_health_pair", "b")
    later = _make.queue(s.kernel, s.clock.clock, catalog=events_load.parse_all(SMALLER))
    rows, _ = later.waiting(TG, digest=False)
    assert {r.seq: r.flaw for r in rows} == {gone: "kind", other: "variant"}, "строка не по каталогу без пометки"
    assert {r.seq: r.flaw for r in later.pending()} == {gone: "kind", other: "variant"}
    assert later.settle(TG, [gone, other], "delivered") == 2


def test_the_migration_reminder_waits_once_and_ready_replaces_not_up(shipped):
    shipped.ev.emit("evt_migration_needed", "ready", {})
    again, = shipped.ev.emit("evt_migration_needed", "ready", {})
    assert shipped.seqs() == [again], "напоминания о переезде копятся"
    shipped.ev.emit("evt_migration_needed", "interface_pending", {"why": "timeout"})
    ready, = shipped.ev.emit("evt_migration_needed", "ready", {})
    assert shipped.seqs() == [ready], "«готово» не сменило ждущее «не поднялся»"


def test_after_300_signals_the_ring_gives_the_last_256_in_a_row(s):
    for _ in range(300):
        s.ev.signal("sig_health_changed", {"keys": []})
    got = [x.n for x in s.q.signals(10)]
    assert got == list(range(45, 301)) and got[0] > 11, "кольцо отдало не 256 последних подряд"
