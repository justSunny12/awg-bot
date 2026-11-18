"""Подписчик-интерфейс очереди: `wait`, `waiting`, `ack`, `withdraw` — что получает бот и что делают исходы.

Цена ошибки: неотправленное при сбое Telegram теряется; итог операции приходит через неделю; тревога,
которую такт повторяет, копится сотней сообщений; после простоя приходит сотня сообщений вместо
сводки; срочное, которое никто не увидел, не уходит письмом; сообщение заблокировавшему бота
повторяется неделями; администратор с двумя аккаунтами получает уведомления только на один.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To

from . import _make

ALARM = "evt_gateway_uplink_down"           # тревога: срочное, без срока, нить, письмо через 15 мин и «сразу»
RESULT = "evt_gateway_link_keys_failed"     # итог: сутки
INFO = "evt_reserveSwitch_primary_back"     # справка: 6 часов
CALM = "evt_interface_service_down"         # несрочное без срока


@pytest.fixture
def st(tmp_path):
    stand = _make.queue_stand(tmp_path)
    admin = _make.participant(1, _make.ADAPTER, _make.ADAPTER, roles=("admin",))
    stand.people.add(admin, admin=True)
    yield stand
    stand.kernel.close()


def _kinds(batch):
    return [e.kind for e in batch.events]


# ── что отдаётся ─────────────────────────────────────────────────────────────

def test_an_event_to_the_administrator_is_one_row_to_the_role_and_not_per_account(st):
    """На все аккаунты администратора строку шлёт интерфейс по привязкам; в очереди — одна строка роли."""
    st.emit(RESULT)
    batch = st.api.wait("telegram", timeout_s=0)
    (event,) = batch.events
    assert event.kind == RESULT and event.to == To("admin"), \
        "событие администратору адресовано не роли (получит только один аккаунт)"
    assert st.api.ack("telegram", [event.seq]) == 1
    assert st.api.wait("telegram", timeout_s=0).events == (), "доставленное отдано снова"


def test_wait_gives_waiting_rows_in_issue_order_and_does_not_write(st):
    a, = st.emit(RESULT)
    b, = st.emit(CALM)
    assert [e.seq for e in st.api.wait("telegram", timeout_s=0).events] == [a, b]
    assert [e.seq for e in st.api.wait("telegram", timeout_s=0).events] == [a, b], \
        "взятое и не подтверждённое не отдано снова"
    st.act_as(_make.CLI)
    states = {e.seq: e.state for e in st.api.recent(10)}
    assert states == {a: "new", b: "new"}, "чтение ждущих изменило строки"


def test_wait_with_nothing_to_give_answers_empty_without_waiting_when_told_zero(st):
    assert st.api.wait("telegram", timeout_s=0).events == ()


class Watched(threading.Condition):
    """Условная переменная повода, которая говорит, что ожидающий уже ждёт: выпуск после этого кончает
    ожидание только побудкой, а не тем, что номер повода сменился до ожидания."""

    def __init__(self) -> None:
        super().__init__()
        self.waiting = threading.Event()

    def wait(self, timeout: float | None = None) -> bool:
        self.waiting.set()
        return super().wait(timeout)


def test_an_event_issued_while_waiting_ends_the_wait(st):
    """Выпуск будит длинный опрос сразу, а не по его сроку (25 с; ответ требуется за секунды)."""
    cond = Watched()
    st.queue._ring._cond = cond
    got: list[object] = []
    waiter = threading.Thread(target=lambda: got.append(st.api.wait("telegram", timeout_s=25)), daemon=True)
    waiter.start()
    assert cond.waiting.wait(timeout=10), "ожидание не началось"
    st.emit(CALM)
    waiter.join(timeout=5)
    assert got and _kinds(got[0]), "выпуск не разбудил ожидание подписчика — оно ждёт срок"


def test_kinds_narrow_the_answer_and_turn_the_digest_off(st):
    for _ in range(12):
        st.emit(RESULT)
    keep, = st.emit(CALM)
    st.clock.shift(minutes=3)
    batch = st.api.wait("telegram", timeout_s=0, kinds=[CALM])
    assert [e.seq for e in batch.events] == [keep] and batch.digests == (), \
        "ворота бота шлюза получили чужие события или сводку"


# ── сроки по видам ───────────────────────────────────────────────────────────

def test_an_alarm_waits_without_a_term(st):
    seq, = st.emit(ALARM)
    st.clock.shift(days=30)
    assert seq in st.seqs(), "тревога снята сроком"


def test_a_result_waits_a_day(st):
    seq, = st.emit(RESULT)
    st.clock.shift(hours=23, minutes=59)
    assert seq in st.seqs()
    st.clock.shift(minutes=2)
    assert seq not in st.seqs(), "итог ждал дольше суток"


def test_an_information_waits_six_hours(st):
    seq, = st.emit(INFO, "auto")
    st.clock.shift(hours=5, minutes=59)
    assert seq in st.seqs()
    st.clock.shift(minutes=2)
    assert seq not in st.seqs(), "справка ждала дольше шести часов"


def test_a_row_past_its_term_is_not_given_even_if_not_taken_off_yet(st):
    seq, = st.emit(RESULT)
    st.clock.shift(days=2)
    assert st.api.wait("telegram", timeout_s=0).events == ()
    assert st.api.ack("telegram", [seq]) == 0, "подтверждено то, чей срок вышел"


def test_a_network_failure_of_a_row_past_its_term_mails_nothing(st):
    """Срочное с письмом «сразу» и сроком в сутки: сбой канала по вышедшей строке письма не зовёт."""
    seq, = st.emit("evt_reserveSwitch_rf_transit_lost", "", {"peer": "Beta", "reason": "timeout"})
    st.clock.shift(days=2)
    assert st.api.ack("telegram", [seq], "failed_network") == 0
    assert st.letters.sent == []


# ── нить и повтор тревоги ────────────────────────────────────────────────────

def test_a_repeated_alarm_replaces_the_waiting_one(st):
    for _ in range(5):
        st.emit(ALARM)
    assert len([e for e in st.api.waiting("telegram") if e.kind == ALARM]) == 1, \
        "повторяемая тревога копится, а не заменяет ждущую"


def test_withdraw_takes_off_the_waiting_rows_of_the_thread_for_the_recipient(st):
    seq, = st.emit(CALM)
    thread = st.api.waiting("telegram")[0].thread
    assert thread, "у события с нитью каталога нет ключа нити"
    assert st.api.withdraw(thread, To("admin")) == 1
    assert seq not in st.seqs()
    assert st.api.withdraw(thread, To("admin")) == 0, "повтор снятия снял что-то ещё"


# ── сводка после простоя ─────────────────────────────────────────────────────

def test_more_than_ten_calm_events_after_a_pause_come_as_one_digest(st):
    calm = [st.emit(RESULT)[0] for _ in range(11)]
    alarm, = st.emit(ALARM)
    st.clock.shift(minutes=3)
    batch = st.api.wait("telegram", timeout_s=0)
    assert [e.seq for e in batch.events] == [alarm], "срочное ушло в сводку или несрочное — по одному"
    (digest,) = batch.digests
    assert digest.to == To("admin") and set(digest.seqs) == set(calm)
    assert sum(g.count for g in digest.groups) == 11
    assert st.api.ack("telegram", list(digest.seqs)) == 11, "сводка не подтверждается одним вызовом"
    assert st.api.wait("telegram", timeout_s=0).digests == ()


def test_the_oldest_waiting_more_than_an_hour_folds_the_calm_ones(st):
    one, = st.emit(RESULT)
    st.clock.shift(hours=1, minutes=1)
    two, = st.emit(CALM)
    batch = st.api.wait("telegram", timeout_s=0)
    assert batch.events == () and set(batch.digests[0].seqs) == {one, two}, \
        "после простоя больше часа несрочное пришло россыпью"


def test_waiting_gives_rows_without_the_digest(st):
    calm = [st.emit(RESULT)[0] for _ in range(11)]
    st.clock.shift(minutes=3)
    assert [e.seq for e in st.api.waiting("telegram")] == calm, "waiting свернул строки в сводку"


# ── исходы доставки ──────────────────────────────────────────────────────────

def test_a_network_failure_keeps_the_row_waiting(st):
    seq, = st.emit(RESULT)
    assert st.api.ack("telegram", [seq], "failed_network") == 1
    assert seq in st.seqs(), "сбой сети снял неотправленное"


def test_an_event_the_messenger_refused_not_by_network_is_considered_said(st):
    """Бот заблокирован: строка снимается и не приходит через недели."""
    seq, = st.emit(RESULT)
    assert st.api.ack("telegram", [seq], "failed_other") == 1
    assert seq not in st.seqs(), "отказ не по сети — строка ждёт и повторится"
    assert st.api.ack("telegram", [seq], "delivered") == 0


def test_a_repeated_ack_changes_nothing(st):
    seq, = st.emit(RESULT)
    assert st.api.ack("telegram", [seq]) == 1
    assert st.api.ack("telegram", [seq]) == 0, "повтор подтверждения принят второй раз"


def test_a_subscriber_naming_the_other_channel_is_refused(st):
    seq, = st.emit(RESULT)
    st.act_as(_make.BOT)
    with pytest.raises(ApiError) as e:
        st.api.ack("cli", [seq])
    assert (e.value.name, e.value.data.get("why")) == ("invalid", "channel")
    st.act_as(_make.CLI)
    with pytest.raises(ApiError) as e:
        st.api.ack("telegram", [seq])
    assert (e.value.name, e.value.data.get("why")) == ("invalid", "channel")
    assert seq in st.seqs(), "подтверждение не того входа сняло строку"


# ── письмо ───────────────────────────────────────────────────────────────────

def test_an_urgent_event_unconfirmed_for_15_minutes_goes_by_mail_once(st):
    at = st.clock.moment()
    st.emit(ALARM)
    st.clock.shift(minutes=14)
    st.escalate()
    assert st.letters.sent == [], "письмо раньше срока эскалации"
    st.clock.shift(minutes=2)
    st.escalate()
    st.escalate()
    assert len(st.letters.sent) == 1, "срочное без подтверждения не ушло письмом (или ушло дважды)"
    text, queued_at, nobot = st.letters.sent[0]
    assert nobot is False, "письмо по сроку у сервера — с «нет бота»"
    assert queued_at == at, "письмо по сроку — без момента события (уходит не сразу)"


def test_a_confirmed_urgent_event_does_not_go_by_mail(st):
    seq, = st.emit(ALARM)
    st.api.ack("telegram", [seq])
    st.clock.shift(minutes=30)
    st.escalate()
    assert st.letters.sent == [], "подтверждённое срочное ушло письмом"


def test_an_event_with_mail_now_goes_by_mail_at_once_on_a_network_failure(st):
    seq, = st.emit(ALARM)
    st.api.ack("telegram", [seq], "failed_network")
    assert len(st.letters.sent) == 1, "срочное с письмом «сразу» не ушло при сбое канала"
    assert st.letters.sent[0][1] == "", "письмо «сразу» помечено как запоздавшее"
    st.clock.shift(minutes=20)
    st.escalate()
    assert len(st.letters.sent) == 1, "о той же тревоге второе письмо по сроку"


def test_a_letter_that_did_not_go_is_retried_by_the_next_tick(st):
    st.letters.ok = False
    st.emit(ALARM)
    st.clock.shift(minutes=16)
    st.escalate()
    assert len(st.letters.sent) == 1
    st.letters.ok = True
    st.clock.shift(minutes=1)
    st.escalate()
    assert len(st.letters.sent) == 2, "неушедшее письмо не повторено следующим тактом"
    st.clock.shift(minutes=1)
    st.escalate()
    assert len(st.letters.sent) == 2, "ушедшее письмо повторено"


class _Template:
    """Шаблон события на месте шаблонов `render.events`: слова — у области слов; модуль обязан отдать письму
    простую форму шаблона тройки события (а не имя записи каталога)."""

    def __init__(self, asked: list) -> None:
        self.asked = asked

    def plain(self, fields, tz) -> str:
        self.asked.append(dict(fields))
        return "DUMMY-простая-форма"


def test_the_letter_carries_the_words_of_the_event_not_its_record_name(st, monkeypatch):
    from awgbot.render import events as render
    asked: list = []
    triples: list = []

    def find(kind, variant, role):
        triples.append((kind, variant, role))
        return _Template(asked)

    monkeypatch.setattr(render, "find", find)
    st.emit(ALARM)
    st.clock.shift(minutes=16)
    st.escalate()
    text = st.letters.sent[0][0]
    assert text == "DUMMY-простая-форма", "письмо несёт не простую форму шаблона события"
    assert ALARM not in text and triples == [(ALARM, "", "admin")], "шаблон взят не по тройке события"


def test_a_failure_of_the_templates_does_not_lose_the_letter(st, monkeypatch):
    """Шаблоны не загрузились — письмо уходит запасной строкой, а не теряется (и такт ядра не падает)."""
    from awgbot.render import events as render

    def broken(kind, variant, role):
        raise RuntimeError("DUMMY: templates broken")

    monkeypatch.setattr(render, "find", broken)
    st.emit(ALARM)
    st.clock.shift(minutes=16)
    st.escalate()
    assert len(st.letters.sent) == 1 and st.letters.sent[0][0].strip(), "срочное без шаблонов не ушло письмом"


def test_an_event_issued_between_the_read_and_the_wait_ends_the_wait_at_once(st, monkeypatch):
    """Длинный опрос: событие, выпущенное после чтения очереди и до ожидания, не ждёт конца опроса — номер
    повода прочитан до чтения, и ожидание кончается сразу."""
    import threading
    signals = st.queue.signals
    issued: list[int] = []

    def reading(after: int):
        got = signals(after)
        if not issued:
            issued.extend(st.emit(CALM))                     # между чтением очереди и ожиданием
        return got

    monkeypatch.setattr(st.queue, "signals", reading)
    got: list[object] = []
    waiter = threading.Thread(target=lambda: got.append(st.api.wait("telegram", timeout_s=20)), daemon=True)
    waiter.start()
    waiter.join(timeout=5)
    assert got and [e.seq for e in got[0].events] == issued, "событие между чтением и ожиданием ждало конца опроса"
