"""`say`: слово второй стороне по живой сессии; сессии нет — `False`, ничего не копится."""
from __future__ import annotations

from awgbot.agent.wire.pair import words

from ._make import wait


def test_say_over_a_live_session_sends_the_word_once(inviter):
    """Цена ошибки: подпакет думает, что сказал (`True`), а слово не ушло — журнал или кворум ждут ответа зря."""
    inviter.run()
    peer, side, _ = inviter.open()
    assert inviter.session.say(words.Blocks(addrs=("198.51.100.40",))) is True
    got = [g for g in inviter.drain(peer, side)]
    assert [g.kind for g in got] == ["blocks"]
    assert got[0].word == words.Blocks(addrs=("198.51.100.40",))


def test_say_without_a_session_is_false_and_nothing_is_kept_for_later(inviter):
    """Цена ошибки: слова копятся без сессии и уходят пачкой в новую — устаревшие решения исполняются второй стороной."""
    inviter.run()
    assert inviter.session.say(words.Blocks(addrs=("198.51.100.41",))) is False
    peer, side, _ = inviter.open()
    assert [g.kind for g in inviter.drain(peer, side)] == [], "слово, сказанное без сессии, ушло позже"


def test_say_after_the_session_broke_is_false(inviter):
    """Цена ошибки: `True` в мёртвый сокет — подпакет не повторит слово, когда сессия поднимется."""
    inviter.run()
    peer, side, _ = inviter.open()
    peer.close()
    assert wait(lambda: inviter.view().up is False)
    assert inviter.session.say(words.Blocks(addrs=())) is False


def test_say_before_run_is_false(inviter):
    """Цена ошибки: сразу после старта (задача ещё не поднялась) `say` падает или отвечает `True`."""
    assert inviter.session.say(words.Blocks(addrs=())) is False
    assert inviter.session.alive() is False


def test_pair_ok_is_never_said_into_the_ordinary_session(inviter):
    """Цена ошибки: тело `pair_ok` с ключами линка уходит второму серверу прежней пары по обычной сессии — или
    копится и уходит позже."""
    inviter.run()
    peer, side, _ = inviter.open()
    assert inviter.session.say(words.PairOk(sealed="DUMMY")) is False
    inviter.engine.tick()
    assert [g.kind for g in inviter.drain(peer, side)] == [], "pair_ok ушёл в обычную сессию"
    assert not peer.closed and inviter.view().up is True
