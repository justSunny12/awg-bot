"""Канал без лишнего: повтор `role` не опережает первое слово открытия; новая сессия, которая вытеснила прежнюю и
сама не открылась, закрывает за неё; срок строки держит и соединение, капающее по байту.

Цена ошибки: такт живости шлёт `role` сессии раньше шага смены ключей — шлюз закрепляет выбор не тех ключей,
смена срывается по сроку; запись о сессии и память частей живут после конца сессии до следующего подключения
шлюза; соединение без перевода строки держит место слушателя до предела длины строки.
"""
from __future__ import annotations

import contextlib
import socket
import threading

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
    sess.role_sent = None                                 # первое слово открытия ещё не ушло
    w.tick("slots.liveness")
    assert w.slots.say(1, "upd", words.body("upd")) is True
    assert conn.take().kind == "upd", "повтор role ушёл раньше первого слова открытия"


def test_a_session_that_displaced_an_open_one_and_failed_to_open_closes_for_it(w, monkeypatch):
    gw = w.usable_slot(1)
    w.live(1)
    w.listen()
    w.session(1)
    assert until(lambda: w.slots.channel_alive(1))
    w.trail.clear()

    def boom(*_a, **_k):
        raise RuntimeError("DUMMY")

    monkeypatch.setattr(record, "opened", boom)
    with contextlib.suppress(Exception):
        w.session(1, again(gw))
    state = _ctx(w).store.state
    assert until(lambda: state.text("gwlink_session", 1) is None), "запись о сессии пережила обе сессии"
    assert until(lambda: [a["slot"] for a in w.trail.of("rider.upd.closed")] == [1])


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
