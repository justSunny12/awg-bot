"""Уведомления шлюза в очередь сервера (`slots/notes`): слово `note` обычной сессии пригодного слота ложится
`notify.eventq.adopt` со слотом сессии и ключом повтора `<n>@<at>`, ответ `note_ack` — эхо ключа после записи.

`ok` — строка легла, ключ уже принят или такое же событие ждёт (`put`, `known`, `same`); `full` — у слота ждёт
потолок (сессия цела, шлюз пришлёт позже); `form` — номер, возраст, срок не годны или приём отказал `invalid`.
Сбой приёма — отказ сессии без ответа. Сессия сопряжения и шлюз другой линии слова не доносят. Снятие слота и уход
записи его устройства снимают ждущие уведомления шлюза в своей транзакции.

Цена ошибки: уведомление шлюза пропадает (ответ `ok` без записи — шлюз снял строку), ложится дважды (повтор после
обрыва отвечен отказом — шлюз снимает строку или шлёт её вечно), ложится чужому слоту или от заявки сопряжения,
не прошедшей код; «полно» рвёт сессию — шлюз переподключается и снова упирается в потолок; снятый шлюз годами
висит непрочитанным в чате администратора.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.slots.notes.part import key
from awgbot.proto.errors import ApiError
from tests5.slots.channel._make import Chan, again, alive_word
from tests5.slots._pipe import wait
from tests5.slots.join._make import Session, Stand, first_of

AT = "2026-12-18T10:00:00+05:00"
NOTE = {"n": 7, "at": AT, "age": 30, "left": 600, "kind": "evt_gateway_link_keys_switched", "variant": "",
        "fields": {"a": 1}, "quiet": True, "actions": ["do:retry"]}


@pytest.fixture
def w(tmp_path):
    stand = Chan(tmp_path / "s")
    yield stand
    stand.close()


def _open(w, n=1, *slots):
    for s in (n, *slots):
        w.usable_slot(s)
    w.listen()
    conn, _ = w.session(n)
    return conn


def _note(conn, **over):
    assert conn.send(conn.gw.word("note", {**NOTE, **over}))
    return conn.take("note_ack")


def _adopted(w):
    return w.low.eventq.calls_of("adopt")


def test_a_note_lies_in_the_server_queue_as_an_event_of_the_slot_of_its_session(w):
    conn = _open(w, 2, 1)
    ack = _note(conn)
    assert ack.body == {"n": 7, "at": AT, "ok": True}
    assert _adopted(w) == [{"slot": 2, "key": key(7, AT), "kind": NOTE["kind"], "variant": "",
                            "fields": json.dumps({"a": 1}), "age": 30, "left": 600, "quiet": True, "mailed": False,
                            "actions": ["do:retry"]}]


def test_a_note_without_a_term_lies_without_one_and_a_loud_one_stays_loud(w):
    conn = _open(w)
    body = {k: v for k, v in NOTE.items() if k != "left"}
    assert conn.send(conn.gw.word("note", {**body, "quiet": False}))
    assert conn.take("note_ack").body["ok"] is True
    [call] = _adopted(w)
    assert (call["left"], call["quiet"]) == (None, False)


@pytest.mark.parametrize("answer", ["known", "same"])
def test_a_key_taken_before_and_the_same_event_still_waiting_are_ok(w, answer):
    w.low.eventq.reset("adopt").answer("adopt", answer)
    conn = _open(w)
    assert _note(conn).body == {"n": 7, "at": AT, "ok": True}


def test_full_is_answered_full_and_the_session_goes_on(w):
    w.low.eventq.reset("adopt").answer("adopt", "full")
    conn = _open(w)
    assert _note(conn).body == {"n": 7, "at": AT, "ok": False, "why": "full"}
    assert alive_word(w, conn, conn.gw), "«полно» закрыло сессию"


def test_a_note_the_queue_refuses_as_out_of_form_is_answered_form(w):
    w.low.eventq.reset("adopt").refuse("adopt", "invalid", {"why": "form"})
    conn = _open(w)
    assert _note(conn).body == {"n": 7, "at": AT, "ok": False, "why": "form"}
    assert alive_word(w, conn, conn.gw)


@pytest.mark.parametrize("over", [{"n": 0}, {"n": -1}, {"age": -1}, {"left": 0}])
def test_a_note_with_a_number_age_or_term_out_of_bounds_is_answered_form_and_lays_nothing(w, over):
    conn = _open(w)
    assert _note(conn, **over).body == {"n": over.get("n", 7), "at": AT, "ok": False, "why": "form"}
    assert _adopted(w) == []


@pytest.mark.parametrize("error", [RuntimeError("база"), ApiError("unavailable")])
def test_a_failing_queue_ends_the_session_without_an_answer(w, error):
    w.low.eventq.reset("adopt").raises("adopt", error)
    conn = _open(w)
    assert conn.send(conn.gw.word("note", NOTE))
    assert conn.closed()
    assert [m.kind for m in conn.got if m.kind == "note_ack"] == [], "ответ на уведомление, которое не легло"


def test_notes_of_a_session_are_taken_and_answered_in_their_order(w):
    conn = _open(w)
    for n in (3, 1, 2):
        assert conn.send(conn.gw.word("note", {**NOTE, "n": n}))
    assert [conn.take("note_ack").body["n"] for _ in range(3)] == [3, 1, 2]
    assert [c["key"] for c in _adopted(w)] == [key(n, AT) for n in (3, 1, 2)]


def test_a_note_in_a_join_session_breaks_it_and_lays_nothing(tmp_path):
    """Сессия сопряжения несёт только слова сопряжения: заявка, не прошедшая код, уведомлений не шлёт."""
    w = Stand(tmp_path)
    try:
        j = w.issue().join
        gw = w.gws[j.slot]
        s = Session(w, gw, j.slot)
        first_of(s.send(gw.join_hello(j.id)), "join_eph")
        got = s.send(gw.word("note", NOTE))
        assert [m.kind for m in got if m.kind == "note_ack"] == []
        assert w.low.eventq.calls_of("adopt") == [], "уведомление заявки сопряжения легло в очередь сервера"
        assert wait(lambda: s.conn.closed), "сессия сопряжения приняла слово обычной сессии"
    finally:
        w.close()


def test_a_gateway_of_another_line_brings_no_note(w):
    gw = w.usable_slot(1)
    w.listen()
    conn = w.connect(1, again(gw, line="6.0.0", agent="6.0.2"))
    conn.hello()
    assert conn.take().kind == "need_release"
    conn.send(conn.gw.word("note", NOTE))
    assert conn.closed()
    assert _adopted(w) == []


def test_removing_a_slot_forgets_the_waiting_notes_of_that_slot(w):
    w.usable_slot(1, w.admin_device("Pi1"))
    w.usable_slot(2, w.admin_device("Pi2"))
    with w.admin_acts():
        w.slots.remove(2)
    assert w.low.eventq.calls_of("forget") == [{"slot": 2}]


def test_a_slot_stays_when_its_notes_cannot_be_forgotten(w):
    w.usable_slot(1, w.admin_device("Pi1"))
    w.low.eventq.reset("forget").raises("forget", RuntimeError("база"))
    with w.admin_acts(), pytest.raises(RuntimeError):
        w.slots.remove(1)
    assert [int(s.id) for s in w.slots.list()] == [1], "слот снят, а уведомления его шлюза остались ждать"


def test_the_leaving_record_of_a_slot_device_forgets_its_notes(w):
    d = w.admin_device("Pi1")
    w.usable_slot(1, d)
    assert w.devices.discard(d) is True
    assert w.low.eventq.calls_of("forget") == [{"slot": 1}]
