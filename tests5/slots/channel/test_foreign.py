"""Чужая форма (`slots.md` I.2, I.6, I.7, II.12, II.13; II.11 п. 50, 51): приветствие, у которого подпись сошлась
ключом канала слота, а постоянной части формы 5.x нет (`kinds.first` → `None`; в 5.0.0 так приходит шлюз 4.2.x),
закрывается молча — в сокет ни байта; слот — «голая карточка» с `line = None`. Поставщик `ForeignHello`, если
привязан, сначала решает, взять ли соединение (`ForeignSession`: подпись нонсом шлюза, нонс сервера в первом слове,
`seq` у слотов). Слова семейства `u42` канал только возит: исполнителю `Rider u42`, а без него — как незнакомые.

Сторона карточки (`update_start`, `updatable`) — `base/test_bare_card.py`; здесь — сторона канала.

Цена ошибки: сервер отвечает шлюзу 4.2 словом своей формы — тот считает это сессией и стучится каждые пять
секунд, засоряя линк и журнал; слот шлюза 4.2 считается рабочим; переходный пакет не получает соединения и не
может сказать шлюзу «обновись» — шлюз застревает на 4.2 до ручной команды; соединение, отданное пакету,
пропускает повтор строк; без пакета в сборке слова `u42` рвут сессию шлюза 5.x.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import forms
from awgbot.proto.release import LINE, VERSION
from tests5.slots._make import moment
from tests5.wire.gwchan import _make as words

from ._make import WAIT_S, again, events, raw_word, until


def _foreign(w, n=1):
    """Слот стал «голой карточкой» чужой формы (`line = None`)."""
    def done():
        other = w.slots.channel(n).other
        return other is not None and other.line is None
    return until(done)


def _hello_42(w, n=1):
    """Приветствие 4.2.0 литералом (`Gw.hello_42`) в новом соединении; ответ — соединение."""
    gw = again(w.gws[n])
    conn = w.connect(n, gw)
    conn.hello(gw.hello_42())
    return conn


# ── без поставщика ───────────────────────────────────────────────────────────

def test_a_42_hello_gets_not_a_byte_and_makes_a_bare_card(w):
    w.usable_slot(1)
    w.listen()
    conn = _hello_42(w)
    assert conn.rest() == b"", "сервер ответил приветствию чужой формы"
    assert _foreign(w)
    assert w.slots.get(1).usable is False
    assert w.slots.channel(1).other == m.OtherLine(version=None, line=None, need=VERSION, gateway=True,
                                                   since=moment(w.clock.now()), updatable=False)
    got = events(w, "evt_gateway_line_other")
    assert [e.variant for e in got] == ["gateway"]
    assert got[0].fields.get("version") is None and got[0].fields["need"] == VERSION
    assert w.trail.of("rider.upd.opened") == []


def test_a_second_42_hello_tells_nothing_again(w):
    w.usable_slot(1)
    w.listen()
    assert _hello_42(w).rest() == b""
    assert _foreign(w)
    assert _hello_42(w).rest() == b""
    assert len(events(w, "evt_gateway_line_other")) == 1, "событие на каждое переподключение шлюза 4.2"


def test_a_transferred_slot_meeting_its_42_gateway_stays_as_it_was(w):
    """Ключ уже с `line = None` (положен переносом с выпуском шлюза) — не меняется, событий нет."""
    w.transfer_slot(1, version="4.2.0")
    w.listen()
    assert _hello_42(w).rest() == b""
    assert w.slots.channel(1).other.version == "4.2.0", "выпуск шлюза, записанный переносом, стёрт"
    assert w.events("slots").kinds() == []


def test_a_first_word_that_is_not_a_hello_is_a_foreign_form(w):
    gw = w.usable_slot(1)
    w.listen()
    conn = w.connect(1)
    conn.hello(gw.hello_raw(words.body("snap"), kind="snap"))
    assert conn.rest() == b""
    assert _foreign(w)


def test_a_hello_whose_release_is_not_a_release_is_a_foreign_form(w):
    gw = w.usable_slot(1)
    w.listen()
    conn = w.connect(1)
    conn.hello(gw.hello_raw(gw.hello_body(agent="five")))
    assert conn.rest() == b""
    assert _foreign(w)


def test_the_foreign_gateway_back_on_the_server_line_is_told_back(w):
    w.usable_slot(1)
    w.listen()
    assert _hello_42(w).rest() == b""
    assert _foreign(w)
    w.session(1, again(w.gws[1], line=LINE, agent=VERSION))
    assert w.slots.get(1).usable is True
    assert until(lambda: [e.fields["slot"] for e in events(w, "evt_gateway_line_back")] == [1])


def test_a_5x_hello_of_another_line_after_the_foreign_form_is_a_change(w):
    w.usable_slot(1)
    w.listen()
    assert _hello_42(w).rest() == b""
    assert _foreign(w)
    conn = w.connect(1, again(w.gws[1], line="6.0.0", agent="6.0.0"))
    conn.hello()
    assert conn.take().kind == "need_release"
    assert until(lambda: w.slots.channel(1).other.line == "6.0.0")
    assert [e.fields.get("version") for e in events(w, "evt_gateway_line_other")] == [None, "6.0.0"]


# ── с поставщиком ────────────────────────────────────────────────────────────

def test_the_provider_is_asked_after_the_state_is_written_and_a_no_closes_silently(make):
    w = make(foreign=True)
    w.usable_slot(1)
    seen: list[bool] = []
    w.up.set("foreign_hello.take", lambda **a: seen.append(w.slots.get(1).usable) or False)
    w.listen()
    conn = _hello_42(w)
    assert conn.rest() == b"", "после «не беру» поставщика сервер что-то написал"
    calls = w.trail.of("foreign_hello.take")
    assert [a["slot"] for a in calls] == [1]
    assert calls[0]["hello"]["agent"] == "4.2.0" and "caps" in calls[0]["hello"], "приветствие отдано не как есть"
    assert seen == [False], "поставщика спросили до записи состояния «чужая линия»"


def test_a_42_hello_without_a_nonce_is_not_given_to_the_provider(make):
    w = make(foreign=True)
    gw = w.usable_slot(1)
    w.listen()
    body = {"proto": 2, "agent": "4.2.0", "lists_hash": "", "svc_hash": "", "own_hash": "", "caps": ["id1"]}
    conn = w.connect(1)
    conn.hello(gw.hello_raw(body))
    assert conn.rest() == b""
    assert w.trail.of("foreign_hello.take") == []


class _Taken:
    """Поставщик, который берёт соединение: сессии — тесту."""

    def __init__(self, w):
        self.sessions = []
        w.up.set("foreign_hello.take", self)

    def __call__(self, **args):
        self.sessions.append(args["session"])
        return True

    def one(self, i=0):
        assert until(lambda: len(self.sessions) > i), "поставщику не отдали соединение"
        return self.sessions[i]


def _read(conn, gw, last):
    line = conn.line()
    assert line, "сервер закрыл соединение поставщика"
    return envelope.unpack(gw.key, line, last_seq=last, nonce=gw.nonce)


def test_a_taken_session_is_signed_with_the_gateway_nonce_and_numbered(make):
    w = make(foreign=True)
    w.usable_slot(1)
    taken = _Taken(w)
    w.listen()
    gw = again(w.gws[1])
    conn = w.connect(1, gw)
    conn.hello(gw.hello_42())
    session = taken.one()
    assert session.opened_at == moment(w.clock.now())
    assert session.send("u42_wait", words.body("u42_wait")) is True
    first = _read(conn, gw, None)
    assert first["t"] == "u42_wait" and first.get("nonce"), "первое слово сервера без его нонса"
    assert session.send("u42_check", words.body("u42_check")) is True
    second = _read(conn, gw, int(first["seq"]))
    assert second["t"] == "u42_check" and "nonce" not in second
    srv_nonce = envelope.nonce_from(first["nonce"])
    conn.send(raw_word(gw, "u42_state", words.body("u42_state"), nonce=srv_nonce))
    got = session.recv(WAIT_S)
    assert got is not None and got["t"] == "u42_state" and got["stage"] == "ready", got
    assert {"seq", "ts"} <= set(got)


def test_a_replay_in_a_taken_session_ends_it(make):
    w = make(foreign=True)
    w.usable_slot(1)
    taken = _Taken(w)
    w.listen()
    gw = again(w.gws[1])
    conn = w.connect(1, gw)
    conn.hello(gw.hello_42())
    session = taken.one()
    session.send("u42_wait", words.body("u42_wait"))
    srv_nonce = envelope.nonce_from(_read(conn, gw, None)["nonce"])
    conn.send(raw_word(gw, "u42_state", words.body("u42_state"), nonce=srv_nonce))
    assert session.recv(WAIT_S) is not None
    conn.send(raw_word(gw, "u42_state", words.body("u42_state"), nonce=srv_nonce, seq=gw.seq))
    assert session.recv(WAIT_S) is None, "повтор строки прошёл в соединении поставщика"
    assert session.send("u42_ok", {}) is False, "сессия после повтора не закрыта"
    assert conn.closed()


def test_the_second_session_of_the_slot_closes_the_taken_one(make):
    w = make(foreign=True)
    w.usable_slot(1)
    taken = _Taken(w)
    w.listen()
    first_conn = _hello_42(w)
    first = taken.one(0)
    _hello_42(w)
    taken.one(1)
    assert first.recv(WAIT_S) is None
    assert first.send("u42_ok", {}) is False, "вытесненное соединение поставщика живо"
    assert first_conn.closed()


def test_a_body_that_is_no_dict_or_too_long_is_the_provider_error(make):
    w = make(foreign=True)
    w.usable_slot(1)
    taken = _Taken(w)
    w.listen()
    _hello_42(w)
    session = taken.one()
    with pytest.raises(ValueError):
        session.send("u42_wait", ["not", "a", "dict"])
    with pytest.raises(ValueError):
        session.send("u42_wait", {"pad": "x" * (envelope.MAX_LINE + 1)})
    session.close()
    session.close()                                    # идемпотентно


# ── слова `u42` в сессии формы 5.x ───────────────────────────────────────────

def test_u42_words_without_an_executor_are_skipped_like_unknown(w):
    gw = w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    conn.send(gw.word("u42_state", words.body("u42_state")))
    conn.send(gw.snap())
    assert until(lambda: w.slots.snapshot(1) is not None), "слово u42 без исполнителя сорвало сессию"
    assert w.slots.channel_alive(1)


def test_u42_words_go_to_their_executor(make):
    w = make(foreign=True)
    gw = w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    conn.send(gw.word("u42_state", words.body("u42_state")))
    got = until(lambda: w.trail.of("rider.u42.word"))
    assert [(a["slot"], a["msg"].kind, dict(a["msg"].body)) for a in got] == [
        (1, "u42_state", words.body("u42_state"))]
    assert w.trail.of("rider.u42.opened") == [{"slot": 1, "version": gw.agent}]


def test_a_u42_word_over_its_ceiling_is_dropped_and_the_session_lives(make):
    w = make(foreign=True)
    gw = w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    conn.send(raw_word(gw, "u42_state", {"pad": "x" * (forms.U42_MAX + 1)}))
    conn.send(gw.word("u42_state", words.body("u42_state")))
    got = until(lambda: w.trail.of("rider.u42.word"))
    assert [dict(a["msg"].body) for a in got] == [words.body("u42_state")], "тело выше потолка u42 дошло"
    assert w.slots.channel_alive(1)
