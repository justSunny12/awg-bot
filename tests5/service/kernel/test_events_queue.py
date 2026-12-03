"""Очередь событий ядра (`kernel/events/`): выпуск по каталогу, сроки, нити, сводка, положение
интерфейса установки, придержанные строки, действие «после доставки», сигналы.

Цена ошибки: событие откатившегося действия уходит человеку; повторяемая тревога копится сотней
сообщений за простой канала или вытесняется несрочным; после простоя интерфейса приходит сотня
сообщений; шлюз без бота копит события, которые некому забрать, и не шлёт письмо о срочном; строка
участнику, который ещё не открыл диалог с нынешним ботом, уходит в никуда и считается доставленной.
"""
from __future__ import annotations

import logging
import threading

import pytest

from awgbot.agent.kernel.events import KERNEL, Ack, EmitError
from awgbot.proto import events_load
from awgbot.proto.eventq import To
from tests5.kit import FakeClock, kernel_db

from . import _make

CATALOG = '''
[evt_health_note]
owner = "agent.health"
audience = ["admin"]
ttl = "none"
[evt_health_note.fields]
n = "int"

[evt_health_down]
owner = "agent.health"
audience = ["admin"]
ttl = "none"
thread = "health_link:{n}"
[evt_health_down.fields]
n = "int"

[evt_health_up]
owner = "agent.health"
audience = ["admin"]
ttl = "none"
thread = "health_link:{n}"
clears = true
[evt_health_up.fields]
n = "int"

[evt_health_alarm]
owner = "agent.health"
audience = ["admin"]
urgency = "critical"
ttl = "none"
thread = "health_link:{n}"
escalate = "mail:15m"
mail_now = true
[evt_health_alarm.fields]
n = "int"

[evt_health_short]
owner = "agent.health"
audience = ["admin"]
ttl = "2h"

[evt_health_quiet]
owner = "agent.health"
audience = ["admin"]
urgency = "silent"
ttl = "24h"
digest = "daily"

[evt_health_until]
owner = "agent.health"
audience = ["admin"]
ttl = "until:end"
[evt_health_until.fields]
end = "moment"

[evt_health_told]
owner = "agent.health"
audience = ["admin"]
ttl = "none"
after_ack = "health.told"

[evt_health_eager]
owner = "agent.health"
audience = ["admin"]
ttl = "none"
after_ack = "health.armed"

[evt_health_people]
owner = "agent.health"
audience = ["user", "admin"]
ttl = "none"

[evt_health_access]
owner = "agent.health"
audience = ["admin"]
urgency = "critical"
ttl = "none"
mail_always = true

[evt_health_once]
owner = "agent.health"
audience = ["admin"]
ttl = "none"
dedup = "once:{n}"
[evt_health_once.fields]
n = "int"

[sig_health_changed]
owner = "agent.health"
[sig_health_changed.fields]
keys = "list<str>"

[evt_health_ask]
owner = "agent.health"
audience = ["admin"]
ttl = "none"
thread = "health_ask:{n}"
live = "ask:{n}"
[evt_health_ask.fields]
n = "int"

[evt_health_ask_closed]
owner = "agent.health"
audience = ["admin"]
urgency = "silent"
ttl = "none"
thread = "health_ask:{n}"
clears = true
live = "ask:{n}"
live_end = true
[evt_health_ask_closed.fields]
n = "int"
'''

TG = "telegram"


class World:
    def __init__(self, tmp_path, *, strict: bool = True) -> None:
        self.path = tmp_path / "a.db"
        self.kernel = kernel_db(self.path)
        self.clock = FakeClock()
        self.q = _make.queue(self.kernel, self.clock.clock, strict=strict, catalog=events_load.parse_all(CATALOG))
        self.ev = self.q.emitter
        self.letters: list[str] = []

    def mail(self, ok: bool = True) -> None:
        self.q.mail_by(self)
        self._ok = ok

    def alert(self, text: str, queued_at: str, nobot: bool) -> bool:
        self.letters.append(queued_at)
        return self._ok

    def seqs(self, **kw) -> list[int]:
        rows, _ = self.q.waiting(TG, digest=False, **kw)
        return [r.seq for r in rows]

    def state(self, seq: int) -> str:
        found = [r for r in self.q.recent(500) if r.seq == seq]
        assert found, f"строки {seq} нет"
        return found[0].state


@pytest.fixture
def w(tmp_path):
    world = World(tmp_path)
    yield world
    world.kernel.close()


# ── выпуск ───────────────────────────────────────────────────────────────────

def test_an_event_is_a_row_per_recipient_under_one_event_number(w):
    a, b = w.ev.emit("evt_health_people", "", {}, to=[To("user", 3), To("admin")])
    rows = {r.seq: r for r in w.q.recent(10)}
    assert rows[a].eid == rows[b].eid and {rows[a].to, rows[b].to} == {To("user", 3), To("admin")}
    one, = w.ev.emit("evt_health_note", "", {"n": 1})
    assert {r.seq: r for r in w.q.recent(10)}[one].to == To("admin"), "без адресатов — не администратору"


def test_an_event_of_a_rolled_back_action_is_not_there(w):
    with pytest.raises(ValueError):
        with w.kernel.tx(owner="health"):
            w.ev.emit("evt_health_note", "", {"n": 1})
            raise ValueError("DUMMY")
    assert w.seqs() == [] and w.q.recent(10) == ()


def test_an_event_out_of_the_catalog_fails_at_the_place_of_emission_in_tests(w):
    with pytest.raises(EmitError):
        w.ev.emit("evt_health_nosuch", "", {})
    with pytest.raises(EmitError):
        w.ev.emit("evt_health_note", "", {"n": "one"})


def test_at_work_such_an_event_reaches_the_administrator_flawed(tmp_path):
    world = World(tmp_path, strict=False)
    seq, = world.ev.emit("evt_health_nosuch", "", {"x": 1})
    row, = world.q.recent(10)
    assert row.seq == seq and row.to == To("admin") and row.flaw, "событие не по каталогу потеряно молча"


# ── сроки ────────────────────────────────────────────────────────────────────

def test_an_event_past_its_lifetime_is_not_handed_out_and_the_read_writes_nothing(w):
    short, = w.ev.emit("evt_health_short")
    keep, = w.ev.emit("evt_health_note", "", {"n": 1})
    w.clock.shift(hours=1, minutes=59)
    assert w.seqs() == [short, keep]
    w.clock.shift(minutes=2)
    assert w.seqs() == [keep], "вышедшее по сроку отдано подписчику"
    assert w.state(short) == "new", "чтение ждущих сняло строку само"
    w.q.escalate()
    assert (w.state(short), w.state(keep)) == ("expired", "new"), "такт ядра не снял вышедшее по сроку"
    assert w.q.settle(TG, [short], "delivered") == 0, "снятое по сроку подтверждено"


def test_the_lifetime_may_end_at_a_moment_from_the_fields(w):
    quiet, = w.ev.emit("evt_health_quiet")
    until, = w.ev.emit("evt_health_until", "", {"end": "2026-01-15T15:00:00+02:00"})    # 16:00 в поясе хранения
    w.clock.shift(hours=3, minutes=59)
    assert w.seqs() == [quiet, until]
    w.clock.shift(minutes=2)
    assert w.seqs() == [quiet], "событие пережило момент из своего поля"


def test_an_event_with_a_term_by_a_field_without_the_field_is_refused_and_writes_nothing(w):
    with pytest.raises(EmitError):
        w.ev.emit("evt_health_until")
    assert w.seqs() == []


# ── нити ─────────────────────────────────────────────────────────────────────

def test_a_later_event_of_a_thread_replaces_the_earlier_waiting_ones(w):
    a, = w.ev.emit("evt_health_down", "", {"n": 1})
    b, = w.ev.emit("evt_health_up", "", {"n": 1})
    c, = w.ev.emit("evt_health_down", "", {"n": 1})
    other, = w.ev.emit("evt_health_down", "", {"n": 2})
    assert w.seqs() == [c, other]
    assert (w.state(a), w.state(b)) == ("replaced", "replaced")


def test_an_urgent_event_is_replaced_only_by_the_all_clear_of_its_thread(w):
    alarm, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    w.ev.emit("evt_health_down", "", {"n": 1})
    assert w.state(alarm) == "new", "срочное вытеснено несрочным"
    up, = w.ev.emit("evt_health_up", "", {"n": 1})
    assert w.state(alarm) == "replaced" and w.seqs() == [up]


def test_a_repeated_alarm_replaces_the_waiting_one_and_keeps_its_letter(w):
    """Тревогу такт повторяет, пока она не дошла: ждёт одна последняя; письмо о ней ушло — второго нет."""
    w.mail()
    first, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    assert w.q.settle(TG, [first], "failed_network") == 1 and len(w.letters) == 1, "письмо «сразу» не ушло"
    second, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    third, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    assert (w.state(first), w.state(second), w.state(third)) == ("replaced", "replaced", "new")
    assert [r.seq for r in w.q.pending()] == [third] and w.q.pending()[0].mailed, "отметка письма потеряна"
    w.clock.shift(minutes=20)
    assert w.q.escalate() == 0 and len(w.letters) == 1, "второе письмо о той же тревоге"


def test_withdraw_takes_off_only_the_waiting_ones_of_the_thread(w):
    done, = w.ev.emit("evt_health_down", "", {"n": 1})
    assert w.q.settle(TG, [done], "delivered") == 1
    waiting, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    other, = w.ev.emit("evt_health_alarm", "", {"n": 2})
    assert w.ev.withdraw("health_link:1") == 1
    assert (w.state(done), w.state(waiting), w.state(other)) == ("acked", "replaced", "new")
    assert w.ev.withdraw("health_link:1") == 0


def test_an_unconfirmed_urgent_event_is_mailed_after_its_term_once(w):
    w.mail()
    w.ev.emit("evt_health_alarm", "", {"n": 1})
    w.clock.shift(minutes=14)
    assert w.q.escalate() == 0 and w.letters == []
    w.clock.shift(minutes=2)
    assert w.q.escalate() == 1 and len(w.letters) == 1
    assert w.q.escalate() == 0, "письмо по сроку второй раз"


# ── сводка ───────────────────────────────────────────────────────────────────

def test_more_than_ten_calm_events_fold_into_a_digest_and_urgent_ones_do_not(w):
    calm = [w.ev.emit("evt_health_note", "", {"n": i})[0] for i in range(9)]
    calm += [w.ev.emit("evt_health_quiet")[0], w.ev.emit("evt_health_quiet")[0]]
    alarm, = w.ev.emit("evt_health_alarm", "", {"n": 50})
    user, = w.ev.emit("evt_health_people", "", {}, to=[To("user", 3)])
    rows, digests = w.q.waiting(TG)
    assert len(rows) == 13 and digests == (), "много событий разом — ещё не простой"
    w.clock.shift(minutes=2)
    rows, digests = w.q.waiting(TG)
    assert [r.seq for r in rows] == [alarm, user]
    (to, groups, seqs, mailed, top), = digests
    assert to == To("admin") and dict(groups) == {"health": 9, "daily": 2} and seqs == tuple(calm) and mailed == 0
    assert top == "normal", "сводка с несрочной строкой названа тихой"


def test_a_digest_of_silent_rows_only_carries_silent_as_its_top_urgency(w):
    quiet = [w.ev.emit("evt_health_quiet")[0] for _ in range(11)]
    w.clock.shift(minutes=2)
    rows, digests = w.q.waiting(TG)
    (_, _, seqs, _, top), = digests
    assert rows == () and seqs == tuple(quiet) and top == "silent"


def test_two_calm_events_older_than_an_hour_fold_and_a_single_one_does_not(w):
    one, = w.ev.emit("evt_health_note", "", {"n": 1})
    w.clock.shift(hours=1, minutes=1)
    rows, digests = w.q.waiting(TG)
    assert [r.seq for r in rows] == [one] and digests == ()
    two, = w.ev.emit("evt_health_note", "", {"n": 2})
    rows, digests = w.q.waiting(TG)
    assert rows == () and digests[0][2] == (one, two)


# ── придержанные строки ──────────────────────────────────────────────────────

def test_rows_to_held_recipients_are_not_handed_out_nor_folded_and_wait_their_term(w):
    """Участник без отметки «диалог открыт» у нынешнего бота: строка ждёт и уходит, когда отметку поставят."""
    to_seven = [w.ev.emit("evt_health_people", "", {}, to=[To("user", 7)])[0] for _ in range(12)]
    other, = w.ev.emit("evt_health_people", "", {}, to=[To("user", 8)])
    w.clock.shift(minutes=2)

    def held(to: To) -> bool:
        return to == To("user", 7)

    rows, digests = w.q.waiting(TG, held=held)
    assert [r.seq for r in rows] == [other] and digests == (), "придержанная строка отдана или вошла в сводку"
    assert all(w.state(s) == "new" for s in to_seven), "придержанная строка снята"
    rows, digests = w.q.waiting(TG, held=lambda to: False)
    assert set(digests[0][2]) == set(to_seven), "после отметки строки не отданы"


# ── положение интерфейса установки ───────────────────────────────────────────

def test_without_an_interface_events_do_not_wait_and_mail_now_goes_at_the_issue(w):
    w.mail()
    w.q.own_channel_by(lambda: False, absent=lambda: True)
    w.ev.emit("evt_health_note", "", {"n": 1})
    w.ev.emit("evt_health_alarm", "", {"n": 1})
    assert len(w.letters) == 1, "запись с письмом «сразу» не ушла письмом при выпуске"
    assert w.seqs() == [] and w.q.waiting_count() == 0, "у установки без интерфейса события ждут"
    w.clock.shift(hours=1)
    assert w.q.escalate() == 0 and len(w.letters) == 1, "эскалация по сроку при интерфейсе, которого нет"


def test_without_an_own_channel_eager_actions_run_at_the_issue_and_events_still_wait(w):
    armed: list[int] = []
    w.q.on_ack("health.armed", Ack(lambda row: armed.append(row.seq), eager=True))
    w.q.on_ack("health.told", Ack(lambda row: armed.append(-row.seq)))
    w.q.own_channel_by(lambda: False, absent=lambda: False)
    eager, = w.ev.emit("evt_health_eager", "", {})
    told, = w.ev.emit("evt_health_told", "", {})
    assert armed == [eager], "действие eager не исполнено при выпуске (или исполнено обычное)"
    assert w.seqs() == [eager, told], "шлюз с ботом до /start: события обязаны ждать подписчика"


def test_with_an_own_channel_actions_wait_for_the_delivery(w):
    armed: list[int] = []
    w.q.on_ack("health.armed", Ack(lambda row: armed.append(row.seq), eager=True))
    w.q.own_channel_by(lambda: True, absent=lambda: False)
    seq, = w.ev.emit("evt_health_eager", "", {})
    assert armed == []
    assert w.q.settle(TG, [seq], "delivered") == 1 and armed == [seq]


# ── подтверждение ────────────────────────────────────────────────────────────

def test_the_action_after_delivery_runs_once_in_the_transaction_of_the_ack(w):
    ran: list[int] = []
    w.q.on_ack("health.told", Ack(lambda row: ran.append(row.seq)))
    seq, = w.ev.emit("evt_health_told", "", {})
    assert w.q.settle(TG, [seq], "delivered") == 1 and ran == [seq]
    assert w.q.settle(TG, [seq], "delivered") == 0 and ran == [seq], "действие после доставки — дважды"


def test_a_failed_action_after_delivery_leaves_the_event_waiting(w):
    def bad(row) -> None:
        raise RuntimeError("DUMMY")

    w.q.on_ack("health.told", Ack(bad))
    seq, = w.ev.emit("evt_health_told", "", {})
    assert w.q.settle(TG, [seq], "delivered") == 0, "отказ действия — строка не принята"
    assert w.state(seq) == "new", "строка принята, хотя действие отказало"


def test_an_undeliverable_event_is_taken_off_and_a_network_failure_keeps_it(w):
    a, = w.ev.emit("evt_health_note", "", {"n": 1})
    b, = w.ev.emit("evt_health_note", "", {"n": 2})
    w.q.settle(TG, [a], "failed_other")
    w.q.settle(TG, [b], "failed_network")
    assert (w.state(a), w.state(b)) == ("failed", "new")


# ── сигналы и ожидание повода ────────────────────────────────────────────────

def test_a_signal_goes_after_the_commit_and_not_after_a_rollback(w):
    with w.kernel.tx(owner="health"):
        w.ev.signal("sig_health_changed", {"keys": ["a"]})
        assert w.q.signals(0) == (), "сигнал ушёл до коммита"
    with pytest.raises(ValueError):
        with w.kernel.tx(owner="health"):
            w.ev.signal("sig_health_changed", {"keys": ["b"]})
            raise ValueError("DUMMY")
    w.ev.signal("sig_health_changed", {"keys": ["c"]})
    got = w.q.signals(0)
    assert [(s.n, s.fields["keys"]) for s in got] == [(1, ["a"]), (2, ["c"])]
    assert [s.n for s in w.q.signals(1)] == [2]
    with pytest.raises(EmitError):
        w.ev.signal("sig_health_nosuch", {})


class Watched(threading.Condition):
    """Условная переменная повода, которая говорит, что ожидающий уже ждёт: выпуск после этого кончает
    ожидание только побудкой, а не тем, что номер повода сменился до ожидания."""

    def __init__(self) -> None:
        super().__init__()
        self.waiting = threading.Event()

    def wait(self, timeout: float | None = None) -> bool:
        self.waiting.set()
        return super().wait(timeout)


def test_the_wait_ends_on_a_committed_event(w):
    """Подписчик ждёт повода условной переменной: выпуск в другом потоке будит его сразу, а не срок
    (срок — десять минут, ответ требуется за секунды)."""
    cond = Watched()
    w.q._ring._cond = cond
    got: list[bool] = []
    since = w.q.mark()
    waiter = threading.Thread(target=lambda: got.append(w.q.wait(600, since=since)), daemon=True)
    waiter.start()
    assert cond.waiting.wait(timeout=10), "ожидание не началось"
    w.ev.emit("evt_health_note", "", {"n": 1})
    waiter.join(timeout=5)
    assert got == [True], "выпуск не разбудил ожидание — оно ждёт срок"


def test_the_waiting_count_skips_the_lapsed_and_the_other_roles(w):
    w.ev.emit("evt_health_short")
    w.ev.emit("evt_health_note", "", {"n": 1})
    w.ev.emit("evt_health_people", "", {}, to=[To("user", 3)])
    assert w.q.waiting_count() == 2
    w.clock.shift(hours=2, minutes=1)
    assert w.q.waiting_count() == 1, "вышедшее по сроку или чужой роли — в счёте"


# ── что очереди называет вход процесса ───────────────────────────────────────

def _write_as(kernel, owner: str) -> None:
    with kernel.tx(owner=owner):
        kernel.conn().execute("INSERT INTO action_log (at, actor, op, target, outcome, req) "
                              "VALUES ('', 'cli:root', 'x.y', '', 'ok', '')")


def test_rows_of_the_queue_are_committed_under_the_owner_it_was_given(tmp_path):
    """Строки очереди пишутся под модулем, названным при создании: такт, ждущий записей очереди, будится."""
    kernel = kernel_db(tmp_path / "a.db")
    try:
        heard: list[frozenset[str]] = []
        kernel.on_commit(lambda c: heard.append(c.owners))
        q = _make.queue(kernel, FakeClock().clock, catalog=events_load.parse_all(CATALOG), owner="notify.eventq")
        q.emitter.emit("evt_health_note", "", {"n": 1})
        assert heard == [frozenset({"notify.eventq"})], "коммит строки очереди не назвал её владельца"
    finally:
        kernel.close()


def test_a_commit_of_a_named_module_is_a_reason_for_the_wait_and_others_are_not(w):
    w.q.wake_on(["identity"])
    since = w.q.mark()                             # отсчёт поводов — с этого места
    _write_as(w.kernel, "devices")
    _write_as(w.kernel, "")
    assert w.q.wait(0, since=since) is False, "коммит чужого модуля или без владельца разбудил ожидание"
    _write_as(w.kernel, "identity")
    assert w.q.wait(0, since=since) is True, "коммит модуля, названного входом процесса, — не повод"


def test_the_letter_is_written_by_the_text_given_with_the_mailer(w):
    texts: list[str] = []

    class Mailer:
        def alert(self, text: str, queued_at: str, nobot: bool) -> bool:
            texts.append(text)
            return True

    w.q.mail_by(Mailer(), text=lambda row: f"слово:{row.kind}")
    w.q.own_channel_by(lambda: False, absent=lambda: True)
    w.ev.emit("evt_health_alarm", "", {"n": 1})
    assert texts == ["слово:evt_health_alarm"], "письмо написано не словами, данными входом процесса"


def test_without_a_mailer_no_letter_goes_and_no_mark_is_put(w):
    alarm, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    w.clock.shift(minutes=20)
    assert w.q.escalate() == 0
    row, = w.q.pending()
    assert row.seq == alarm and not row.mailed, "отметка письма без почтальона"


def test_signals_are_checked_by_the_catalog_the_queue_was_given(w):
    w.ev.signal("sig_health_changed", {"keys": ["a"]})
    with pytest.raises(EmitError):
        w.ev.signal("sig_settings_changed", {"keys": ["a"]})       # есть в поставке, нет в каталоге очереди
    assert [s.name for s in w.q.signals(0)] == ["sig_health_changed"]


# ── выпускающий модуля: владелец записи сверяется на месте выпуска ────────────

def test_a_module_emits_its_own_records_as_before(w):
    own = w.q.emitter_of("health")
    seq, = own.emit("evt_health_note", "", {"n": 1})
    own.signal("sig_health_changed", {"keys": ["a"]})
    assert w.seqs() == [seq] and [s.name for s in w.q.signals(0)] == ["sig_health_changed"]
    assert own.withdraw("health_link:1") == 0


def test_in_tests_a_record_of_another_module_fails_at_the_place_and_writes_nothing(w):
    other = w.q.emitter_of("backups")
    with pytest.raises(EmitError, match="evt_health_note"):
        other.emit("evt_health_note", "", {"n": 1})
    with pytest.raises(EmitError, match="sig_health_changed"):
        other.signal("sig_health_changed", {"keys": ["a"]})
    assert w.q.recent(10) == () and w.q.signals(0) == ()


def test_at_work_a_record_of_another_module_is_a_log_line_and_still_goes(tmp_path, caplog):
    world = World(tmp_path, strict=False)
    try:
        other = world.q.emitter_of("backups")
        with caplog.at_level(logging.ERROR, logger="awgbot.kernel.events"):
            seq, = other.emit("evt_health_note", "", {"n": 1})
            other.signal("sig_health_changed", {"keys": ["a"]})
        lines = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
        assert any("evt_health_note" in line and "backups" in line for line in lines), "строки журнала нет"
        assert any("sig_health_changed" in line for line in lines), "строки журнала о сигнале нет"
        row, = world.q.recent(10)
        assert row.seq == seq and not row.flaw, "событие с чужим владельцем потеряно или помечено"
        assert [s.name for s in world.q.signals(0)] == ["sig_health_changed"]
    finally:
        world.kernel.close()


def test_a_name_out_of_the_catalog_is_judged_by_the_catalog_check_not_by_the_owner(w):
    with pytest.raises(EmitError, match="не по каталогу"):
        w.q.emitter_of("backups").emit("evt_health_nosuch", "", {})


def test_the_kernel_view_names_its_owner_and_refuses_records_of_modules(w):
    view = w.q.emitter_of(KERNEL)
    assert view.owner == KERNEL
    with pytest.raises(EmitError):
        view.emit("evt_health_note", "", {"n": 1})
