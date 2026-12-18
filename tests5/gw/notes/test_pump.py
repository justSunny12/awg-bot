"""Уведомления шлюза серверу (`gw.notes`): что уходит, когда строка считается доставленной, ответы сервера, окно,
новая сессия.

Цена ошибки: уведомление теряется (подтверждено записью в сокет, а сервер его не принял; после обрыва не
отправлено снова); администратор получает одно событие дважды или в обратном порядке; одна негодная строка держит
все остальные навсегда (или до новой сессии, если сервер отбросил слово по форме провода); сломавшийся шлюз забивает очередь сервера; чужой ответ подтверждает строку, которой сервер
не видел; уведомления уходят в сессии сопряжения, где сервер ещё не знает шлюза.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.notes import model
from awgbot.agent.wire.gwchan import notes as note_forms
from awgbot.proto.eventq import To

from tests5.service.notify.test_eventq_delivery import Watched

from ._kit import ROLLED, SWITCHED, WAIT_S, Stand

DOWN = "evt_gateway_uplink_down"                 # gw.mon: без срока, со звуком


@pytest.fixture
def s(tmp_path):
    stand = Stand(tmp_path)
    yield stand
    stand.close()


# ── что и когда уходит ───────────────────────────────────────────────────────

def test_nothing_goes_before_a_plain_session_opens(s):
    """Сессия сопряжения `opened` не зовёт: пока его нет, ни выпуск, ни долгое ожидание ничего не шлют."""
    s.emit()
    s.pump.pump()
    assert s.channel.sent == []
    s.open()
    assert len(s.channel.sent) == 1


def test_a_row_goes_as_a_note_with_its_key_age_term_and_fields(s):
    down = s.emit(DOWN, "", fields={"rf_down": True})
    s.q.clock.shift(seconds=90)
    switched = s.emit(SWITCHED, quiet=True)
    s.q.clock.shift(seconds=30)
    s.open()
    first, second = s.channel.sent
    row = s.q.queue._outbox.get(down)
    assert (first["n"], first["at"], first["kind"], first["variant"]) == (down, row.at, DOWN, "")
    assert first["fields"] == {"rf_down": True} and first["age"] == 120
    assert "left" not in first and first["quiet"] is False, "строка без срока ушла со сроком или без звука"
    assert (second["n"], second["age"], second["left"], second["quiet"]) == (switched, 30, 24 * 3600 - 30, True)


def test_rows_to_other_addressees_do_not_go(s):
    mine = s.emit()
    s.emit("evt_subscription_expires_soon", "plain", to=[To("user", 3)])
    s.open()
    assert s.channel.ns() == [mine]


# ── ответы сервера ───────────────────────────────────────────────────────────

def test_a_written_note_is_not_delivered_until_the_server_says_ok(s):
    a = s.emit(ROLLED)
    s.open()
    assert s.channel.ns() == [a] and s.state(a) == ("new", "") and s.ran == []
    s.answer(a)
    assert s.state(a) == ("acked", "server") and s.ran == [a], "доставка без действия владельца"


def test_form_drops_the_row_with_the_owner_action_and_the_queue_goes_on(s):
    a, b = s.emit(ROLLED), s.emit()
    s.open()
    s.answer(a, ok=False, why="form")
    assert s.state(a) == ("failed", "server") and s.ran == [a]
    s.answer(b)
    c = s.emit()
    s.pump.pump()
    assert s.channel.ns() == [a, b, c], "отказ «не по форме» остановил очередь"


def test_full_holds_new_notes_while_those_sent_before_it_may_be_taken_ahead_of_its_retry(s):
    a, b = s.emit(), s.emit()
    s.open()
    s.answer(a, ok=False, why="full")
    c = s.emit()
    s.pump.pump()
    assert s.channel.ns() == [a, b] and s.state(a) == ("new", ""), "после «полно» ушла следующая строка"
    s.answer(b)                                               # место у сервера появилось
    assert s.channel.ns() == [a, b, a, c], "повтор не с той строки, на которой сервер сказал «полно»"


def test_full_is_retried_after_its_term_without_other_answers(s):
    a = s.emit()
    s.open()
    s.answer(a, ok=False, why="full")
    s.mono.t += model.HOLD_S * (1 - model.HOLD_JITTER) - 1
    s.pump.pump()
    assert s.channel.ns() == [a], "повтор раньше срока"
    s.mono.t += 2
    s.pump.pump()
    assert s.channel.ns() == [a, a]


def test_an_unknown_refusal_waits_like_full(s):
    a, b = s.emit(), s.emit()
    s.open()
    at = {b_["n"]: b_["at"] for b_ in s.channel.sent}
    s.channel.sent.clear()
    s.answer(a, at[a], ok=False, why="later")                 # причина более новой линии: поле отброшено
    s.answer(b, at[b], ok=False)
    s.pump.pump()
    assert s.channel.sent == [] and s.state(a) == ("new", "") and s.state(b) == ("new", "")


def test_an_answer_to_a_later_note_drops_the_earlier_unanswered_ones_as_refused(s, caplog):
    """Сервер отвечает на каждое разобранное слово по порядку прихода: ответа на раннее нет, а на позднее есть —
    раннее отброшено каналом сервера (не по форме провода), и ждать его ответа до новой сессии незачем."""
    a, b, c, d = s.emit(ROLLED), s.emit(), s.emit(), s.emit()
    s.open()
    caplog.set_level("ERROR", logger="awgbot.agent.gw.notes")
    s.answer(c)
    assert [s.state(x) for x in (a, b, c, d)] == [("failed", "server")] * 2 + [("acked", "server"), ("new", "")], \
        "ранние без ответа не сняты или снято ушедшее позже"
    assert s.ran == [a], "снятие без действия владельца «не доставить»"
    assert len([r for r in caplog.records if r.levelname == "ERROR"]) == 2, "снятие без строки журнала"
    s.answer(a)
    assert s.state(a) == ("failed", "server"), "поздний ответ на снятое назвал исход второй раз"


def test_an_answer_with_a_strange_key_drops_nothing_before_it(s):
    a, b = s.emit(), s.emit()
    s.open()
    s.answer(b, at="2020-01-01T00:00:00+00:00")
    assert (s.state(a), s.state(b)) == (("new", ""), ("new", "")) and s.eventq.acks == []


def test_a_note_resent_after_full_counts_as_sent_last(s):
    a, b = s.emit(), s.emit()
    s.open()
    s.answer(a, ok=False, why="full")
    s.mono.t += model.HOLD_S * (1 + model.HOLD_JITTER) + 1
    c = s.emit()
    s.pump.pump()
    assert s.channel.ns() == [a, b, a, c]
    s.answer(b)
    assert s.state(a) == ("new", ""), "повтор после «полно» снят ответом на слово, ушедшее до него"
    s.answer(c)
    assert s.state(a) == ("failed", "server")


def test_an_answer_with_a_key_not_sent_confirms_nothing(s):
    a = s.emit()
    s.open()
    at = s.channel.sent[0]["at"]
    s.answer(a, at="2020-01-01T00:00:00+00:00")               # тот же номер, другой момент — другая строка
    s.answer(a + 1, at=at)
    assert s.state(a) == ("new", "") and s.eventq.acks == []
    s.answer(a)
    assert s.state(a) == ("acked", "server")


def test_an_outcome_is_named_once_even_if_the_answer_comes_twice(s):
    a = s.emit(ROLLED)
    s.open()
    at = s.channel.sent[0]["at"]
    s.answer(a)
    s.answer(a, at=at)
    assert s.eventq.acks == [("server", (a,), "delivered")] and s.ran == [a]


# ── окно и сессия ────────────────────────────────────────────────────────────

def test_no_more_than_sixteen_go_without_an_answer(s):
    seqs = [s.emit() for _ in range(20)]
    s.open()
    assert s.channel.ns() == seqs[:16]
    s.answer(seqs[0])
    assert s.channel.ns() == seqs[:17]


def test_a_new_session_sends_everything_unconfirmed_again_from_the_start(s):
    a, b, c = s.emit(), s.emit(), s.emit()
    s.open()
    s.answer(a)
    s.part.closed()
    s.answer(c)                                               # ответ прошлой сессии — уже ничей
    assert (s.state(b), s.state(c)) == (("new", ""), ("new", "")), "ответ прошлой сессии назвал исход"
    s.channel.sent.clear()
    s.open()
    assert s.channel.ns() == [b, c]


def test_a_row_the_closing_session_did_not_take_goes_in_the_next(s):
    cond = Watched()
    s.q.queue._ring._cond = cond
    a = s.emit()
    s.channel.online = False
    s.open()
    assert s.channel.sent == []
    # поток ожидания заведён первым открытием: его первый ход видит строку и отправляет — канал включается, когда
    # поток уже ждёт новых строк (иначе строка уйдёт в старой сессии, и новая законно пошлёт её второй раз)
    assert cond.waiting.wait(timeout=WAIT_S), "поток не ждёт новых строк"
    s.channel.online = True
    s.part.closed()
    s.open()
    assert s.channel.ns() == [a]


def test_a_row_that_does_not_fit_a_word_is_dropped_and_the_rest_goes(s, monkeypatch):
    big = s.emit("evt_softwareUpdate_rolled_back")
    small = s.emit()
    monkeypatch.setattr(note_forms, "FIELDS_BYTES", 10)        # поля первой строки не уложатся в слово
    s.open()
    assert s.channel.ns() == [small]
    assert s.state(big) == ("failed", "server") and s.ran == [big]


def test_a_new_session_does_not_wait_out_the_full_of_the_last_one(s):
    a = s.emit()
    s.open()
    s.answer(a, ok=False, why="full")
    s.part.closed()
    s.open()
    assert s.channel.ns() == [a, a], "новая сессия ждёт срока «полно» прошлой"


def test_monitor_alarm_becomes_armed_only_after_server_ack(s):
    from awgbot.agent.gw.mon.events import ARMED, acks
    from awgbot.agent.gw.mon.store import Store

    store = Store(s.q.kernel, clock=s.q.clock.clock, strict=True)
    s.q.queue.on_ack(ARMED, acks(store)[ARMED])
    seq = s.emit(DOWN)
    assert store.series("egress")[1] is False
    s.open()
    assert store.series("egress")[1] is False
    s.answer(seq)
    assert store.series("egress")[1] is True
