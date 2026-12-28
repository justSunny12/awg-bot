"""Часы сервера перевели при живых линках: ни тревоги, ни обрыва сессий; линк, умерший в миг перевода, замечен в прежний
срок.

Рукопожатия идут через настоящие факты `peers` — там они поправляются; ядро подставное и помнит час хоста, каким он был
в миг рукопожатия.

Цена ошибки: возврат часов сервера объявляет пропавшими все шлюзы разом и рвёт живые сессии; или, наоборот, пропавший
шлюз молчит на всю величину перевода.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.agent.peers.facts import Facts
from awgbot.core.iface.model import PeerState

from .test_silent import HEARD, SILENT, _alive, _gone, _judge, _said, _wait

TURNS = [(600,), (3600,), (-600,), (-3600,), (600, 3600), (-600, -3600), (3600, -3600)]


@pytest.fixture
def w(make):
    w = make()

    def show(iface):
        return tuple(PeerState(pub=p.pub, endpoint=p.endpoint, allowed=p.allowed, rx=p.rx, tx=p.tx, keepalive=None,
                               handshake=int(w.clock.clock.parse(p.handshake).timestamp()))
                     for p in w.low.live.get(iface, []))
    facts = Facts(lanes=None, host=SimpleNamespace(show=show), clock=w.clock.clock)
    w.low.peers.reset("show").answer_with("show", facts.show)
    return w


def _turn(w, turns):
    """Переводы подряд, между ними — полминуты и такт; рукопожатий за это время нет."""
    for n, step in enumerate(turns):
        if n:
            w.clock.shift(seconds=30)
        w.clock.turn(step)
        w.tick("slots.liveness")


@pytest.mark.parametrize("turns", TURNS)
def test_live_links_survive_the_turn_without_a_word(w, turns):
    _alive(w)
    w.clock.shift(seconds=100)
    _turn(w, turns)
    _judge(w)
    ch = w.slots.channel(1)
    assert _said(w) == [] and (ch.online, ch.link_fresh) == (True, True)
    assert w.slots.link(1).ok is True
    _wait(w, 15, shake=True)
    assert _said(w) == [] and w.slots.channel_alive(1)


@pytest.mark.parametrize("turns", [(), *TURNS])
def test_a_link_dead_since_the_turn_is_told_in_its_usual_time(w, turns):
    """Так же выглядит и сон хоста: часы ушли вперёд, линк молчит на деле."""
    _alive(w)
    _turn(w, turns)
    spent = 30 * max(0, len(turns) - 1)
    w.clock.shift(seconds=240 - spent)
    _judge(w)
    assert _said(w) == [] and w.slots.channel_alive(1), "порог не вышел"
    w.clock.shift(seconds=61)
    _judge(w)
    assert _said(w) == [(SILENT, "link")]
    assert w.slots.channel(1).online is False
    _wait(w, 5)
    assert _gone(w), "сессия мёртвого линка живёт дольше прежнего срока"
    _wait(w, 90)                                          # часы проходят прежний час рукопожатия заново
    assert _said(w) == [(SILENT, "link")] and w.slots.channel(1).link_fresh is False


@pytest.mark.parametrize("turns", [(), *TURNS])
def test_the_silence_of_the_agent_keeps_its_time_too(w, turns):
    conn, _ = _alive(w)
    _wait(w, 12, shake=True)                              # отсчёт процесса уже не держит тревоги
    conn.close()
    assert _gone(w)
    _turn(w, turns)
    spent = max(0, len(turns) - 1) / 2
    w.live(1)
    _judge(w)
    assert _said(w) == [], "шлюз, бывший на связи только что, назван молчащим"
    _wait(w, 10 - spent, shake=True)
    assert _said(w) == []
    _wait(w, 2, shake=True)
    assert _said(w) == [(SILENT, "agent")]


@pytest.mark.parametrize("step", [3600, -3600])
def test_a_link_without_a_handshake_waits_its_time_across_the_turn(w, step):
    _alive(w)
    w.low.live.clear()                                    # линк переподнят: рукопожатия ядро не знает
    _judge(w)
    w.clock.turn(step)
    _wait(w, 5)
    assert _said(w) == []
    _wait(w, 1)
    assert _said(w) == [(SILENT, "link")]


def test_the_gateway_told_silent_is_heard_after_the_turn_only_with_a_new_handshake(w):
    _alive(w)
    _wait(w, 6)
    assert _said(w) == [(SILENT, "link")]
    w.clock.turn(-600)
    _wait(w, 3)
    assert _said(w) == [(SILENT, "link")], "перевод часов назад сошёл за связь"
    w.live(1)
    _judge(w)
    assert _said(w) == [(SILENT, "link"), (HEARD, "")]
