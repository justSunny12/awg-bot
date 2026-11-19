"""Пара разных линий ждёт, не рвётся: первое слово другой линии — ответ `need_release{need, line}` и закрытие сессии,
событие автомату `session` (`SessionView.line_peer`); полученный `need_release` — то же; `st` не ходит; первая сессия
одной линии снимает расхождение."""
from __future__ import annotations

import pytest

from awgbot.agent.wire import envelope
from awgbot.agent.wire.pair import words

from ._make import LINE, newer, wait


@pytest.mark.parametrize("their_line", ["5.1.0", "4.0.0"])
def test_a_hello_of_another_line_gets_need_release_and_the_session_closes(inviter, their_line):
    """Цена ошибки: сервер другой линии разбирается целиком и рвёт сессию порчей, либо, хуже, говорит словами
    другой формы — пара разных линий ломает данные вместо того, чтобы ждать обновления."""
    inviter.run()
    peer, side = inviter.connect()
    peer.send(side.first(words.Hello(version=their_line, line=their_line)))
    got = side.take(peer.line())
    assert got.kind == "need_release", f"на hello другой линии ушло {got.kind}"
    assert got.word == words.NeedRelease(need=newer(their_line), line=LINE), "need — старшая, line — своя"
    assert len(envelope.nonce_from(got.nonce)) == envelope.NONCE_BYTES, "первое слово ответившего без нонса"
    assert peer.wait_closed(), "после need_release сессия не закрыта"
    assert peer.line() == b"", "после need_release ушло ещё слово"
    view = inviter.view()
    assert view.line_peer == their_line, "линия второй стороны не легла в строку автомата session"
    assert view.up is False
    assert inviter.routed == [], "остальное первое слово другой линии разобрано и разослано"


def test_only_version_and_line_are_read_from_a_first_word_of_another_line(inviter):
    """Цена ошибки: новая линия вправе менять всё, кроме `version` и `line`; строгий разбор чужого `hello` рвал бы
    пару порчей на каждом стуке вместо `need_release`."""
    inviter.run()
    peer, side = inviter.connect()
    peer.send(side.raw_first("hello", {"version": "5.1.0", "line": "5.1.0", "caps": ["x"], "seen": "zz"}))
    got = side.take(peer.line())
    assert got.kind == "need_release"
    assert got.word.need == "5.1.0"


def test_need_release_from_the_inviter_closes_the_client_session_and_is_kept(acceptor):
    """Цена ошибки: клиент не запоминает, что вторая сторона другой линии, — кворум и рычаг судят по пустому месту."""
    acceptor.run()
    peer, side = acceptor.connect()
    side.take(peer.line())
    peer.send(side.first(words.NeedRelease(need="5.1.0", line="5.1.0")))
    assert peer.wait_closed(), "клиент не закрыл сессию по need_release"
    assert peer.line() == b"", "после need_release клиент что-то сказал (st другой линии не ходит)"
    assert wait(lambda: acceptor.view().line_peer == "5.1.0"), "line_peer не записан по полученному need_release"
    assert acceptor.session.alive() is False


def test_say_is_false_and_keeps_nothing_while_the_session_is_closed_by_need_release(inviter):
    """Цена ошибки: слова копятся до выравнивания линий и уходят стороне новой формы пачкой — порча её данных."""
    inviter.run()
    peer, side = inviter.connect()
    peer.send(side.first(words.Hello(version="5.1.0", line="5.1.0")))
    side.take(peer.line())
    assert peer.wait_closed()
    assert inviter.session.say(words.Blocks(addrs=("198.51.100.9",))) is False
    peer2, side2, _ = inviter.open()                      # линии выровнялись (вторая сторона обновилась)
    assert peer2.wait_idle()
    assert not peer2.has_line(), "слово, сказанное при закрытой сессии, ушло в новую"


def test_the_first_session_of_one_line_clears_the_line_apart(inviter):
    """Цена ошибки: после обновления отстающего сервера пара так и считает линии разными — кворум выключен, переезд не
    начинается навсегда."""
    inviter.run()
    peer, side = inviter.connect()
    peer.send(side.first(words.Hello(version="5.1.0", line="5.1.0")))
    side.take(peer.line())
    assert peer.wait_closed()
    assert inviter.view().line_peer == "5.1.0"
    inviter.open()
    assert wait(lambda: inviter.view().line_peer == ""), "первая сессия одной линии не сняла line_peer"


def test_liveness_while_closed_by_need_release_is_by_receive_and_says_no_down(inviter):
    """Цена ошибки: пара разных линий получает «второй сервер недоступен» каждые 55 секунд, хотя keepalive линка идёт
    и сервер жив."""
    inviter.run()
    peer, side = inviter.connect()
    peer.send(side.first(words.Hello(version="5.1.0", line="5.1.0")))
    side.take(peer.line())
    assert peer.wait_closed()
    for _ in range(30):                                   # две с половиной минуты без слов, keepalive идёт
        inviter.rx = (inviter.rx or 0) + 148
        inviter.live_tick(5)
    assert inviter.events.of("evt_reservePair_peer_down") == [], "живость при need_release судит по словам"
