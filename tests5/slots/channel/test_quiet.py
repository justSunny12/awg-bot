"""Канал без лишнего: повтор `role` и слова частей и верхних не опережают первое слово открытия; новая сессия, которая
вытеснила прежнюю и сама не открылась, закрывает за неё; закрытие, которого база не записала, части и верхние всё
равно получают; срок строки держит и соединение, капающее по байту.

Цена ошибки: такт живости шлёт `role` сессии раньше шага смены ключей — шлюз закрепляет выбор не тех ключей,
смена срывается по сроку; запись о сессии и память частей живут после конца сессии до следующего подключения
шлюза; соединение без перевода строки держит место слушателя до предела длины строки.
"""
from __future__ import annotations

import contextlib
import socket
import threading

from awgbot.agent.kernel.errors import WriteBusy
from awgbot.agent.slots.channel import record
from awgbot.agent.slots.channel.transport import SockConn, TooLong
from tests5.wire.gwchan import _make as words

from ._make import again, until


def _ctx(w):
    return w.built.api._ctx


def test_a_repeated_role_waits_for_the_first_word_of_the_opening(w):
    w.usable_slot(1)
    w.live(1)
    w.listen()
    conn, _ = w.session(1)
    sess = _ctx(w).parts.channel._reg.live(1)
    sent, sess.role_sent = sess.role_sent, None           # первое слово открытия ещё не ушло
    w.tick("slots.liveness")
    sess.role_sent = sent                                 # ушло: слово верхнего — следом, без role между ними
    assert w.slots.say(1, "upd", words.body("upd")) is True
    assert conn.take().kind == "upd", "повтор role ушёл раньше первого слова открытия"


def test_words_of_the_parts_and_the_riders_wait_for_the_first_word_of_the_opening(w):
    w.usable_slot(1)
    w.live(1)
    w.listen()
    conn, _ = w.session(1)
    chan = _ctx(w).parts.channel
    sess = chan._reg.held(1)
    sent, sess.role_sent = sess.role_sent, None           # первое слово открытия ещё не ушло
    assert w.slots.say(1, "upd", words.body("upd")) is False, "слово верхнего ушло раньше первого слова"
    assert chan.send(1, "upd", words.body("upd")) is False, "слово части ушло раньше первого слова"
    assert chan.session_key(1) == sess.key, "шаг смены ключей не видит ключ сессии до первого слова"
    sess.role_sent = sent
    assert w.slots.say(1, "upd", words.body("upd")) is True
    assert conn.take().kind == "upd"


def test_a_session_that_displaced_an_open_one_and_failed_to_open_closes_for_it(w, monkeypatch):
    gw = w.usable_slot(1)
    w.live(1)
    w.listen()
    w.session(1)
    assert until(lambda: w.slots.channel_alive(1))
    w.trail.clear()

    def boom(*_a, **_k):
        raise RuntimeError("DUMMY")

    closed = _spy_closed(w, monkeypatch)
    monkeypatch.setattr(record, "opened", boom)
    with contextlib.suppress(Exception):
        w.session(1, again(gw))
    state = _ctx(w).store.state
    assert until(lambda: state.text("gwlink_session", 1) is None), "запись о сессии пережила обе сессии"
    assert until(lambda: [a["slot"] for a in w.trail.of("rider.upd.closed")] == [1])
    assert until(lambda: closed == [1]), "части слотов о конце вытесненной сессии не узнали"


def test_a_close_the_base_did_not_take_still_closes_the_parts_and_the_riders(w, monkeypatch):
    w.usable_slot(1)
    w.live(1)
    w.listen()
    w.session(1)
    assert until(lambda: w.slots.channel_alive(1))
    w.trail.clear()
    closed = _spy_closed(w, monkeypatch)

    def busy(*_a, **_k):
        raise WriteBusy()

    monkeypatch.setattr(record, "closed", busy)
    _ctx(w).parts.channel.drop(1)
    assert until(lambda: closed == [1]), "отказ записи закрытия оставил память части"
    assert until(lambda: [a["slot"] for a in w.trail.of("rider.upd.closed")] == [1])


def _spy_closed(w, monkeypatch):
    """Слоты, о закрытии сессии которых узнала часть документа (её `words()` — она сама)."""
    part = _ctx(w).parts.cfg
    real = part.closed
    got: list[int] = []

    def spy(slot):
        got.append(int(slot))
        real(slot)

    monkeypatch.setattr(part, "closed", spy)
    return got


def test_a_line_dripping_without_a_newline_ends_by_the_deadline():
    a, b = socket.socketpair()
    stop = threading.Event()

    def drip() -> None:
        while not stop.is_set():
            try:
                b.send(b"x")
            except OSError:
                return

    t = [0.0]

    def clock() -> float:
        t[0] += 1.0
        return t[0]

    conn = SockConn(a, local="192.0.2.1", peer="192.0.2.2", clock=clock)
    out: list[object] = []

    def read() -> None:
        try:
            out.append(conn.readline(1 << 16, 5.0))
        except TooLong:
            out.append("too_long")

    dripper = threading.Thread(target=drip, daemon=True)
    reader = threading.Thread(target=read, daemon=True)
    dripper.start()
    reader.start()
    reader.join(10)
    stop.set()
    conn.close()
    b.close()
    assert out == [None], f"срок строки не держит соединение, капающее без перевода строки: {out}"
