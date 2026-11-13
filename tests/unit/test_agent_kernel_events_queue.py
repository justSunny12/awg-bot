"""Очередь событий агента (`agent/kernel/events/queue.py`, `outbox.py`): выпуск по каталогу,
нити и «один раз», срок жизни, подписка, подтверждение с действием «после доставки», сводка
после простоя, письмо.

Цена ошибки: событие, выпущенное действием, которое откатилось, уходит человеку; подтверждение
записано, а отметка «сказано» нет (или наоборот) — уведомление повторяется вечно или не приходит
никогда; срочное событие вытеснено несрочным — о беде не узнали; после простоя интерфейса
человеку приходит сотня сообщений; письмо о срочном уходит дважды или не уходит вовсе.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

import pytest

from awgbot.agent.kernel import tables
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import FAILED_NETWORK, FAILED_OTHER, EmitError, Events, To
from awgbot.proto import events_load

pytestmark = pytest.mark.unit

CATALOG = '''
[evt_health_note]
audience = ["admin"]
ttl = "none"
[evt_health_note.fields]
n = "int"

[evt_health_down]
audience = ["admin"]
ttl = "none"
thread = "health_link:{n}"
[evt_health_down.fields]
n = "int"

[evt_health_up]
audience = ["admin"]
ttl = "none"
thread = "health_link:{n}"
clears = true
[evt_health_up.fields]
n = "int"

[evt_health_alarm]
audience = ["admin"]
urgency = "critical"
ttl = "none"
thread = "health_link:{n}"
escalate = "mail:15m"
mail_now = true
[evt_health_alarm.fields]
n = "int"

[evt_health_once]
audience = ["admin", "user"]
ttl = "none"
dedup = "{n}"
[evt_health_once.fields]
n = "int"

[evt_health_short]
audience = ["admin"]
ttl = "2h"

[evt_health_today]
audience = ["admin"]
urgency = "silent"
digest = "daily"

[evt_health_until]
audience = ["admin"]
ttl = "until:end"
[evt_health_until.fields]
end = "moment"

[evt_health_told]
audience = ["admin"]
ttl = "none"
after_ack = "health.told"

[evt_health_gone]
audience = ["admin"]
ttl = "none"
after_fail = "health.gone"

[evt_health_people]
variants = ["plain", "loud"]
audience = ["user", "holder", "admin"]
ttl = "none"
actions = ["open:menu", "do:extend"]
[evt_health_people.variant.loud]
urgency = "critical"

[evt_health_later]
audience = ["admin"]
stage = 6
'''

T0 = datetime(2026, 1, 15, 12, 0, 0, tzinfo=STORE_TZ)
TG = "telegram"


class World:
    def __init__(self, path, *, strict: bool = True) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_services(self.kernel.conn())
        self.t = T0
        self.ev = Events(self.kernel, clock=Clock(now=lambda: self.t), strict=strict,
                         catalog=events_load.parse(CATALOG))

    def later(self, **kw) -> None:
        self.t = self.t + timedelta(**kw)

    def names(self, **kw) -> list[str]:
        return [e.name for e in self.ev.pull(TG, digest=False, **kw).events]

    def state(self, seq: int) -> str:
        return str(self.kernel.conn().execute("SELECT state FROM ev_outbox WHERE seq = ?", (seq,)).fetchone()[0])


@pytest.fixture
def w(tmp_path):
    world = World(tmp_path / "k.db")
    yield world
    world.kernel.close()


@pytest.fixture
def loose(tmp_path):
    world = World(tmp_path / "k.db", strict=False)
    yield world
    world.kernel.close()


# ── выпуск ───────────────────────────────────────────────────────────────────

def test_an_event_is_a_row_per_recipient_under_one_event_number(w):
    seqs = w.ev.emit("evt_health_once", "", {"n": 1}, to=[To("admin"), To("user", 7)])
    got = w.ev.pull(TG, digest=False).events
    assert [e.seq for e in got] == list(seqs) and len({e.eid for e in got}) == 1 and got[0].eid == seqs[0]
    assert [(e.role, e.pid) for e in got] == [("admin", 0), ("user", 7)]
    assert dict(got[0].fields) == {"n": 1} and got[0].at == Clock().moment(T0) and got[0].urgency == "normal"


def test_without_recipients_the_event_goes_to_the_administrator(w):
    w.ev.emit("evt_health_note", "", {"n": 1})
    assert [(e.role, e.pid) for e in w.ev.pull(TG).events] == [("admin", 0)]


def test_an_event_of_a_rolled_back_action_is_not_there(w):
    with pytest.raises(RuntimeError):
        with w.kernel.tx():
            w.ev.emit("evt_health_note", "", {"n": 1})
            raise RuntimeError("DUMMY")
    assert w.names() == []
    with w.kernel.tx():
        w.ev.emit("evt_health_note", "", {"n": 2})
    assert w.names() == ["evt_health_note"]


BAD = {
    "kind": ("evt_health_nope", "", {}, None),
    "variant_unknown": ("evt_health_people", "soft", {}, [To("user", 1)]),
    "variant_missing": ("evt_health_people", "", {}, [To("user", 1)]),
    "variant_extra": ("evt_health_note", "plain", {"n": 1}, None),
    "role_outside": ("evt_health_note", "", {"n": 1}, [To("user", 1)]),
    "user_without_participant": ("evt_health_people", "plain", {}, [To("user")]),
    "nobody": ("evt_health_note", "", {"n": 1}, []),
    "field_missing": ("evt_health_note", "", {}, None),
    "field_extra": ("evt_health_note", "", {"n": 1, "m": 2}, None),
    "field_type": ("evt_health_note", "", {"n": "one"}, None),
    "not_yet": ("evt_health_later", "", {}, None),
}


def test_the_place_keeps_only_the_buttons_it_names_from_the_allowed_ones(w):
    w.ev.emit("evt_health_people", "plain", {}, to=[To("user", 1)])
    w.ev.emit("evt_health_people", "plain", {}, to=[To("user", 1)], actions=["do:extend"])
    w.ev.emit("evt_health_people", "plain", {}, to=[To("user", 1)], actions=[])
    assert [e.actions for e in w.ev.pull(TG, digest=False).events] == [("open:menu", "do:extend"), ("do:extend",), ()]
    with pytest.raises(EmitError):
        w.ev.emit("evt_health_people", "plain", {}, to=[To("user", 1)], actions=["do:destroy"])


@pytest.mark.parametrize("case", sorted(BAD))
def test_an_event_out_of_the_catalog_fails_at_the_place_of_emission_in_tests(w, case):
    kind, variant, fields, to = BAD[case]
    with pytest.raises(EmitError):
        w.ev.emit(kind, variant, fields, to=to)
    assert w.names() == []


@pytest.mark.parametrize("case", sorted(BAD))
def test_at_work_such_an_event_reaches_the_administrator_flawed_and_is_logged(loose, case, caplog):
    kind, variant, fields, to = BAD[case]
    secret = {k: (f"DUMMY-{v}" if isinstance(v, str) else v) for k, v in fields.items()}
    with caplog.at_level(logging.ERROR, logger="awgbot.kernel.events"):
        loose.ev.emit(kind, variant, secret, to=to)
    got = loose.ev.pull(TG).events
    assert [(e.kind, e.role, e.pid, bool(e.flaw), dict(e.fields)) for e in got] == [(kind, "admin", 0, True, {})]
    assert len(caplog.records) == 1 and "DUMMY-" not in caplog.text


def test_the_place_may_lower_the_urgency_but_not_raise_it(w):
    w.ev.emit("evt_health_people", "loud", {}, to=[To("user", 1)], quiet=True)
    w.ev.emit("evt_health_people", "plain", {}, to=[To("user", 1)], quiet=True)
    w.ev.emit("evt_health_people", "loud", {}, to=[To("user", 1)])
    assert [e.urgency for e in w.ev.pull(TG, digest=False).events] == ["silent", "silent", "critical"]


def test_subscribers_are_woken_by_the_commit_of_an_emission_and_not_before(w):
    woken = []
    w.ev.on_emitted(lambda: woken.append(w.names()))
    with w.kernel.tx():
        w.ev.emit("evt_health_note", "", {"n": 1})
        assert woken == [], "подписчик разбужен до коммита — события он ещё не видит"
    assert woken == [["evt_health_note"]]
    with w.kernel.tx():
        w.kernel.conn().execute("UPDATE ev_outbox SET mailed = '' WHERE seq = 0")
    w.ev.ack(TG, 1)
    assert len(woken) == 1, "коммит без выпуска разбудил подписчика"
    with pytest.raises(RuntimeError):
        with w.kernel.tx():
            w.ev.emit("evt_health_note", "", {"n": 2})
            raise RuntimeError("DUMMY")
    w.ev.emit("evt_health_note", "", {"n": 3})
    assert len(woken) == 2


# ── нити и «один раз» ────────────────────────────────────────────────────────

def test_a_later_event_of_a_thread_replaces_the_earlier_waiting_ones(w):
    a, = w.ev.emit("evt_health_down", "", {"n": 1})
    b, = w.ev.emit("evt_health_up", "", {"n": 1})
    c, = w.ev.emit("evt_health_down", "", {"n": 1})
    other, = w.ev.emit("evt_health_down", "", {"n": 2})
    assert [e.seq for e in w.ev.pull(TG, digest=False).events] == [c, other]
    assert (w.state(a), w.state(b)) == ("replaced", "replaced")


def test_an_urgent_event_is_replaced_only_by_the_all_clear_of_its_thread(w):
    alarm, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    w.ev.emit("evt_health_down", "", {"n": 1})
    assert w.state(alarm) == "new", "срочное вытеснено несрочным"
    up, = w.ev.emit("evt_health_up", "", {"n": 1})
    assert w.state(alarm) == "replaced" and [e.seq for e in w.ev.pull(TG, digest=False).events] == [up]


def test_the_same_urgent_event_of_a_thread_replaces_the_waiting_one_and_keeps_its_mail_mark(w):
    """Тревогу такт повторяет, пока она не дошла: за простой канала их не копится — ждёт последняя;
    письмо о ней уже ушло — второго не будет."""
    w.ev.mail_by(lambda ev: True)
    first, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    assert w.ev.ack(TG, first, FAILED_NETWORK) and w.ev.pending()[0].mailed, "письмо «сразу» не ушло"
    second, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    third, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    assert (w.state(first), w.state(second), w.state(third)) == ("replaced", "replaced", "new")
    assert [e.seq for e in w.ev.pending()] == [third] and w.ev.pending()[0].mailed
    w.later(minutes=20)
    assert w.ev.escalate() == 0, "второе письмо о той же тревоге"
    other, = w.ev.emit("evt_health_alarm", "", {"n": 2})
    assert w.state(third) == "new" and w.state(other) == "new", "тревога другой нити вытеснила чужую"


def test_the_escalation_tick_takes_off_the_waiting_ones_whose_term_is_over(w):
    """У установки без интерфейса забирать события некому: срок жизни снимает такт писем."""
    kept, = w.ev.emit("evt_health_note", "", {"n": 1})
    timed, = w.ev.emit("evt_health_short")
    w.later(hours=3)
    w.ev.escalate()
    assert (w.state(kept), w.state(timed)) == ("new", "expired")


def test_withdraw_takes_off_the_waiting_ones_of_a_thread_and_only_them(w):
    """Условие кончилось само (на вопрос ответили): ждущее снято без слов, доставленное не тронуто."""
    done, = w.ev.emit("evt_health_down", "", {"n": 1})
    assert w.ev.ack(TG, done)
    waiting, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    other, = w.ev.emit("evt_health_alarm", "", {"n": 2})
    assert w.ev.withdraw("health_link:1") == 1
    assert (w.state(done), w.state(waiting), w.state(other)) == ("acked", "replaced", "new")
    assert w.ev.withdraw("health_link:1") == 0


def test_the_waiting_count_skips_the_lapsed_and_the_other_roles_and_changes_nothing(w):
    """Счётчик ждущих роли: срок вышел — не в счёт, но строка остаётся ждущей (снимать её — дело
    забора и такта писем); подтверждённое, снятое и чужой роли — не в счёт."""
    short, = w.ev.emit("evt_health_short")
    w.ev.emit("evt_health_note", "", {"n": 1})
    w.ev.emit("evt_health_once", "", {"n": 1}, to=[To("user", 7)])
    acked, = w.ev.emit("evt_health_note", "", {"n": 2})
    assert w.ev.ack(TG, acked)
    gone, = w.ev.emit("evt_health_down", "", {"n": 3})
    w.ev.withdraw("health_link:3")
    assert w.ev.waiting_count() == 2 and w.ev.waiting_count("user") == 1 and w.ev.waiting_count("holder") == 0
    w.later(hours=2)
    assert w.ev.waiting_count() == 1, "срок вышел ровно сейчас — уже не ждёт"
    assert (w.state(short), w.state(gone)) == ("new", "replaced"), "чтение тронуло очередь"
    assert w.ev.waiting_count() == 1 and len(w.ev.pending(("admin",))) == 2


def test_without_an_own_interface_the_letter_goes_at_once_and_the_series_action_runs_at_the_issue(w):
    """Шлюз без бота: письмо — основной канал (без срока эскалации), действие серии — при выпуске;
    со своим интерфейсом оба ждут, как прежде."""
    mailed, armed = [], []
    w.ev.mail_by(lambda ev: mailed.append(ev.seq) or True)
    w.ev.on_ack("health.told", lambda ev: armed.append(ev.seq))
    with_bot, = w.ev.emit("evt_health_told", "", {})
    assert w.ev.escalate() == 0 and (mailed, armed) == ([], [])
    w.ev.own_channel_by(lambda: False, eager=("health.told",))
    alarm, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    told, = w.ev.emit("evt_health_told", "", {})
    assert armed == [told], "действие серии не исполнено при выпуске"
    assert w.ev.escalate() == 1 and mailed == [alarm]
    assert w.ev.escalate() == 0, "письмо о том же второй раз"
    assert w.ev.ack("cli", told) and armed == [told, told], "показ в терминале исполняет действие ещё раз"


def test_recent_pages_back_by_the_number(w):
    seqs = [w.ev.emit("evt_health_note", "", {"n": i})[0] for i in range(5)]
    assert [e.seq for e in w.ev.recent(2)] == seqs[-2:]
    assert [e.seq for e in w.ev.recent(2, before=seqs[-2])] == seqs[1:3]
    assert w.ev.recent(2, before=seqs[0]) == []


def test_a_delivered_event_is_not_touched_by_its_thread(w):
    a, = w.ev.emit("evt_health_down", "", {"n": 1})
    assert w.ev.ack(TG, a)
    w.ev.emit("evt_health_up", "", {"n": 1})
    assert w.state(a) == "acked"


def test_the_thread_is_per_recipient(w):
    w.ev.emit("evt_health_people", "plain", {}, to=[To("user", 1)])
    w.ev.emit("evt_health_people", "plain", {}, to=[To("user", 2)])
    assert len(w.ev.pull(TG, digest=False).events) == 2


def test_once_means_once_per_key_and_recipient_even_after_delivery(w):
    first = w.ev.emit("evt_health_once", "", {"n": 1}, to=[To("admin")])
    assert w.ev.ack(TG, first[0])
    assert w.ev.emit("evt_health_once", "", {"n": 1}, to=[To("admin")]) == ()
    mixed = w.ev.emit("evt_health_once", "", {"n": 1}, to=[To("admin"), To("user", 7)])
    assert [e.role for e in w.ev.pull(TG, digest=False).events] == ["user"] and len(mixed) == 1
    assert len(w.ev.emit("evt_health_once", "", {"n": 2}, to=[To("admin")])) == 1


# ── срок жизни ───────────────────────────────────────────────────────────────

def test_an_event_past_its_lifetime_is_not_delivered(w):
    short, = w.ev.emit("evt_health_short")
    keep, = w.ev.emit("evt_health_note", "", {"n": 1})
    w.later(hours=1, minutes=59)
    assert w.names() == ["evt_health_short", "evt_health_note"]
    w.later(minutes=2)
    assert w.names() == ["evt_health_note"] and w.state(short) == "expired" and w.state(keep) == "new"
    assert w.ev.ack(TG, short) is False, "снятое по сроку событие подтверждено"


def test_the_lifetime_may_end_with_the_day_or_at_a_moment_from_the_fields(w):
    today, = w.ev.emit("evt_health_today")
    until, = w.ev.emit("evt_health_until", "", {"end": "2026-01-15T15:00:00+02:00"})     # 16:00 в поясе хранения
    w.later(hours=3, minutes=59)
    assert w.names() == ["evt_health_today", "evt_health_until"]
    w.later(minutes=2)
    assert w.names() == ["evt_health_today"] and w.state(until) == "expired"
    w.later(hours=8)
    assert w.names() == [] and w.state(today) == "expired"


# ── подписка и подтверждение ─────────────────────────────────────────────────

def test_the_subscriber_gets_events_in_order_from_its_number(w):
    seqs = [w.ev.emit("evt_health_note", "", {"n": i})[0] for i in range(5)]
    assert [e.seq for e in w.ev.pull(TG, since=seqs[1], limit=2).events] == seqs[2:4]
    assert w.ev.ack(TG, seqs[0]) and w.ev.ack(TG, seqs[0]) is False
    assert [e.seq for e in w.ev.pull(TG).events] == seqs[1:]
    assert [e.acked_by for e in w.ev.recent(5)][:1] == [TG]


def test_a_subscriber_sees_only_the_roles_it_can_reach(w):
    w.ev.emit("evt_health_people", "plain", {}, to=[To("user", 1), To("admin")])
    assert [e.role for e in w.ev.pull("cli", roles=["admin"]).events] == ["admin"]
    assert [e.role for e in w.ev.pending(["admin"])] == ["admin"] and len(w.ev.pending()) == 2
    assert w.ev.pull("cli", roles=[]).events == ()


def test_the_action_after_delivery_runs_once_and_in_the_transaction_of_the_ack(w):
    seen = []
    w.ev.on_ack("health.told", lambda ev: seen.append((ev.seq, w.kernel.conn().in_transaction)))
    seq, = w.ev.emit("evt_health_told")
    assert w.ev.ack(TG, seq) and w.ev.ack("cli", seq) is False
    assert seen == [(seq, True)]
    with pytest.raises(ValueError):
        w.ev.on_ack("health.told", lambda ev: None)


def test_a_failed_action_after_delivery_leaves_the_event_waiting(w):
    calls = []

    def told(ev):
        calls.append(ev.seq)
        if len(calls) == 1:
            raise RuntimeError("DUMMY")

    w.ev.on_ack("health.told", told)
    seq, = w.ev.emit("evt_health_told")
    with pytest.raises(RuntimeError):
        w.ev.ack(TG, seq)
    assert w.state(seq) == "new" and w.names() == ["evt_health_told"]
    assert w.ev.ack(TG, seq) and w.state(seq) == "acked" and calls == [seq, seq]


def test_an_event_without_a_registered_action_is_acked_all_the_same(w):
    seq, = w.ev.emit("evt_health_told")
    assert w.ev.ack(TG, seq) and w.state(seq) == "acked"


def test_an_undeliverable_event_is_taken_off_and_a_network_failure_keeps_it(w):
    a, = w.ev.emit("evt_health_note", "", {"n": 1})
    b, = w.ev.emit("evt_health_note", "", {"n": 2})
    assert w.ev.ack(TG, a, FAILED_OTHER) and w.state(a) == "failed"
    assert w.ev.ack(TG, b, FAILED_NETWORK) and w.state(b) == "new"
    assert w.ev.ack(TG, a, FAILED_NETWORK) is False
    with pytest.raises(ValueError):
        w.ev.ack(TG, b, "lost")


# ── письмо ───────────────────────────────────────────────────────────────────

def test_a_network_failure_of_an_event_with_mail_at_once_writes_one_letter(w):
    letters = []
    w.ev.mail_by(lambda ev: letters.append(ev.seq) or True)
    alarm, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    plain, = w.ev.emit("evt_health_note", "", {"n": 1})
    for _ in range(3):
        w.ev.ack(TG, alarm, FAILED_NETWORK)
        w.ev.ack(TG, plain, FAILED_NETWORK)
    assert letters == [alarm]
    assert [bool(e.mailed) for e in w.ev.pending()] == [True, False]
    w.later(minutes=20)
    assert w.ev.escalate() == 0, "по событию с письмом ушло второе"


def test_a_letter_that_did_not_go_is_tried_again(w):
    outcomes = [False, RuntimeError("DUMMY"), True]
    sent = []

    def mailer(ev):
        out = outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        if out:
            sent.append(ev.seq)
        return out

    w.ev.mail_by(mailer)
    alarm, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    for _ in range(3):
        w.ev.ack(TG, alarm, FAILED_NETWORK)
    assert sent == [alarm] and outcomes == []


def test_an_unconfirmed_event_is_mailed_after_its_escalation_time_and_only_once(w):
    letters = []
    w.ev.mail_by(lambda ev: letters.append(ev.name) or True)
    alarm, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    done, = w.ev.emit("evt_health_alarm", "", {"n": 2})
    w.ev.emit("evt_health_note", "", {"n": 1})
    assert w.ev.ack(TG, done)
    w.later(minutes=14)
    assert w.ev.escalate() == 0
    w.later(minutes=2)
    assert w.ev.escalate() == 1 and w.ev.escalate() == 0 and letters == ["evt_health_alarm"]
    assert w.state(alarm) == "new", "письмо сняло событие с очереди"


def test_without_a_mailer_nothing_is_marked_as_mailed(w):
    alarm, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    w.later(minutes=20)
    assert w.ev.escalate() == 0 and w.ev.ack(TG, alarm, FAILED_NETWORK)
    assert [e.mailed for e in w.ev.pending()] == [""]


# ── сводка после простоя ─────────────────────────────────────────────────────

def test_a_few_fresh_events_come_one_by_one(w):
    for i in range(10):
        w.ev.emit("evt_health_note", "", {"n": i})
    batch = w.ev.pull(TG)
    assert len(batch.events) == 10 and batch.digests == ()


def test_more_than_ten_calm_events_fold_into_a_digest_and_urgent_ones_do_not(w):
    calm = [w.ev.emit("evt_health_note", "", {"n": i})[0] for i in range(9)]
    calm += [w.ev.emit("evt_health_today")[0], w.ev.emit("evt_health_today")[0]]
    alarm, = w.ev.emit("evt_health_alarm", "", {"n": 50})
    user, = w.ev.emit("evt_health_people", "plain", {}, to=[To("user", 3)])
    assert len(w.ev.pull(TG).events) == 13 and w.ev.pull(TG).digests == (), "много событий разом — не простой"
    w.later(minutes=2)
    batch = w.ev.pull(TG)
    assert [e.seq for e in batch.events] == [alarm, user]
    digest, = batch.digests
    assert digest.to == To("admin") and dict(digest.groups) == {"health": 9, "daily": 2} and digest.seqs == tuple(calm)
    assert w.ev.ack_many(TG, digest.seqs) == 11
    assert [e.seq for e in w.ev.pull(TG).events] == [alarm, user]


def test_two_calm_events_older_than_an_hour_fold_and_a_single_one_does_not(w):
    one, = w.ev.emit("evt_health_note", "", {"n": 1})
    w.later(hours=1, minutes=1)
    assert [e.seq for e in w.ev.pull(TG).events] == [one]
    two, = w.ev.emit("evt_health_note", "", {"n": 2})
    batch = w.ev.pull(TG)
    assert batch.events == () and batch.digests[0].seqs == (one, two)


def test_the_digest_counts_what_was_already_mailed(w):
    w.ev.mail_by(lambda ev: True)
    seqs = [w.ev.emit("evt_health_note", "", {"n": i})[0] for i in range(11)]
    w.kernel.conn().execute("UPDATE ev_outbox SET mailed = ? WHERE seq IN (?, ?)", ("DUMMY", seqs[0], seqs[1]))
    w.kernel.conn().commit()
    w.later(minutes=2)
    assert w.ev.pull(TG).digests[0].mailed == 2


# ── чтение и уборка ──────────────────────────────────────────────────────────

def test_recent_events_are_listed_with_outcomes_and_by_area(w):
    a, = w.ev.emit("evt_health_note", "", {"n": 1})
    b, = w.ev.emit("evt_health_note", "", {"n": 2})
    w.ev.ack(TG, a)
    assert [(e.seq, e.state) for e in w.ev.recent(10)] == [(a, "acked"), (b, "new")]
    assert [e.seq for e in w.ev.recent(1)] == [b]
    assert [e.seq for e in w.ev.recent(10, "health")] == [a, b] and w.ev.recent(10, "gateway") == []


def test_the_purge_removes_only_what_no_longer_waits(w):
    old, = w.ev.emit("evt_health_note", "", {"n": 1})
    waiting, = w.ev.emit("evt_health_note", "", {"n": 2})
    w.ev.ack(TG, old)
    w.later(days=13)
    assert w.ev.purge() == 0
    w.later(days=2)
    fresh, = w.ev.emit("evt_health_note", "", {"n": 3})
    w.ev.ack(TG, fresh)
    assert w.ev.purge() == 1
    assert [e.seq for e in w.ev.recent(10)] == [waiting, fresh]



def test_the_action_of_an_undeliverable_event_runs_in_the_transaction_of_the_outcome(w):
    """Запись с `after_fail`: «адресату не доставить» зовёт действие в той же транзакции, что
    снимает строку; отказ действия — исход не записан, событие ждёт дальше. Доставка этой
    записи действия не зовёт (у неё `after_ack` нет)."""
    calls: list[int] = []

    def gone(event):
        calls.append(event.seq)
        assert w.kernel.conn().in_transaction
        if len(calls) == 1:
            raise RuntimeError("DUMMY")

    w.ev.on_ack("health.gone", gone)
    seq, = w.ev.emit("evt_health_gone")
    with pytest.raises(RuntimeError):
        w.ev.ack(TG, seq, FAILED_OTHER)
    assert w.state(seq) == "new" and calls == [seq]
    assert w.ev.ack(TG, seq, FAILED_OTHER) and w.state(seq) == "failed" and calls == [seq, seq]
    assert w.ev.ack(TG, seq, FAILED_OTHER) is False and calls == [seq, seq]
    other, = w.ev.emit("evt_health_gone")
    assert w.ev.ack(TG, other) and w.state(other) == "acked" and calls == [seq, seq]


def test_events_of_one_family_with_different_optional_parts_do_not_replace_each_other():
    """Настоящий каталог: держателю двух устройств одного профиля — два ждущих события (нить на
    устройство), а повтор о том же устройстве заменяет ждущее."""
    from awgbot.proto import events_load
    record = events_load.catalog()["evt_subscription_expired"].resolved("")
    assert record.thread is not None
    keys = [record.thread.key({"profile": {"id": 7, "name": "A"}, **({"device": {"id": d, "name": "D"}} if d else {})})
            for d in (11, 12, 11, 0)]
    assert len(set(keys)) == 3 and keys[0] == keys[2]
