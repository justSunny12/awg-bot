"""Расхождение часов шлюза и сервера: появляется, меняет сторону и уходит без иных перемен в снимке; доставка
расхождением не считается; часы в норме — ни записей, ни лишних слов; шлюз не на связи — последнее известное.

Цена ошибки: карточка часами зовёт чинить синхронизацию, которая уже в порядке, или молчит об ушедших часах, по которым
идут TLS и расписания шлюза; линк с потерями рисует расхождение, которого нет; каждое слово шлюза пишет в базу.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.db import COUNTERS, Commit
from awgbot.agent.kernel.errors import WriteBusy
from awgbot.agent.slots.channel.skew import NEWS_S, SKEW_S
from tests5.kit import FakeClock

from ._make import Gw, again, until

KEY = "gwlink_skew"
OFF = 600


@pytest.fixture
def gw(w):
    """Шлюз слота 1 со своими часами: идут вместе с часами сервера (`_pass`), переводятся отдельно (`turn`)."""
    own = Gw(1, FakeClock(), priv=w.usable_slot(1).priv)
    own.transport = w.gws[1].transport
    w.gws[1] = own
    w.live(1)
    w.listen()
    return own


def _state(w):
    return w.built.api._ctx.store.state


def _skew(w):
    return w.slots.channel(1).clock_skew


def _pass(w, gw, seconds):
    w.clock.shift(seconds=seconds)
    gw.clock.shift(seconds=seconds)


def _ping(conn, gw):
    """Проба шлюза; ответ — слова сервера до `pong` включительно."""
    assert conn.send(gw.word("ping"))
    got = [conn.take().kind]
    while got[-1] != "pong":
        got.append(conn.take().kind)
    return got


def _near(w, want):
    return until(lambda: _skew(w) is not None and abs(_skew(w) - want) <= 1)


def _back(w, conn, gw):
    """Часы шлюза ушли назад: сервер просит снимок и по нему судит."""
    assert _ping(conn, gw) == ["ask", "pong"]
    assert conn.send(gw.snap())
    assert _ping(conn, gw) == ["pong"], "снимок по просьбе не закрыл вопроса"


def test_the_skew_comes_changes_its_side_and_goes_without_other_news(w, gw):
    conn, _ = w.session(1)
    conn.send(gw.snap())
    assert _ping(conn, gw) == ["pong"] and _skew(w) is None
    gw.clock.turn(-OFF)
    _back(w, conn, gw)
    assert _near(w, -OFF), _skew(w)
    gw.clock.turn(2 * OFF)
    assert _ping(conn, gw) == ["pong"], "ход часов вперёд доставкой не объяснить: спрашивать нечего"
    assert _near(w, OFF), _skew(w)
    gw.clock.turn(-OFF)
    _back(w, conn, gw)
    assert _skew(w) is None, "часы в порядке, а расхождение на карточке"


def test_a_delta_with_nothing_but_its_number_tells_the_clock(w, gw):
    """Так шлюз называет перевод своих часов (`gw/channel/push.py`)."""
    conn, _ = w.session(1)
    conn.send(gw.snap(egress_ok=True))
    gw.clock.turn(OFF)
    conn.send(gw.word("delta", {"rev": 2}))
    assert _near(w, OFF), _skew(w)
    assert w.slots.snapshot(1).egress_ok is True


def test_the_greeting_tells_the_clock_both_ways(w, gw):
    gw.clock.turn(-OFF)
    conn, _ = w.session(1)
    assert _near(w, -OFF), _skew(w)
    conn.close()
    assert until(lambda: not w.slots.channel_alive(1))
    gw.clock.turn(OFF)
    w.session(1, again(gw))
    assert until(lambda: _skew(w) is None), _skew(w)


def test_a_slow_read_of_the_key_is_not_a_skew(w, gw, monkeypatch):
    """Ключ слота даёт служба хоста уже после приветствия: её задержка — не часы шлюза."""
    server = w.built.api._ctx.parts.channel._server
    real = server._slot_key

    def slow(row):
        _pass(w, gw, OFF)
        return real(row)

    monkeypatch.setattr(server, "_slot_key", slow)
    w.session(1)
    assert _state(w).text(KEY, 1) is None


def test_a_word_that_was_long_on_its_way_is_not_a_skew(w, gw):
    conn, _ = w.session(1)
    late = gw.word("ping")
    _pass(w, gw, OFF)
    conn.send(late)
    assert [conn.take().kind, conn.take().kind] == ["ask", "pong"]
    assert _skew(w) is None
    reply = gw.snap()                                     # и ответ на просьбу едет долго
    _pass(w, gw, OFF)
    conn.send(reply)
    assert _ping(conn, gw) == ["pong"]
    assert _skew(w) is None and _state(w).text(KEY, 1) is None, "время в пути записано расхождением"


def test_a_word_sent_before_the_question_does_not_answer_it(w, gw):
    """Слова, застрявшие в пути вместе, приходят разом: второе — не ответ на просьбу, вызванную первым."""
    conn, _ = w.session(1)
    late = [gw.word("ping"), gw.word("delta", {"rev": 2}), gw.word("ping")]
    _pass(w, gw, OFF)
    for line in late:
        conn.send(line)
    kinds = [conn.take().kind for _ in range(4)]
    assert kinds.count("pong") == 2 and _state(w).text(KEY, 1) is None, kinds


def test_an_hour_of_rest_brings_neither_writes_nor_extra_words(w, gw):
    conn, _ = w.session(1)
    conn.send(gw.snap())
    assert _ping(conn, gw) == ["pong"]
    got: list[Commit] = []
    w.kernel.on_commit(got.append)
    for _ in range(12):
        _pass(w, gw, 300)
        assert _ping(conn, gw) == ["pong"]
    assert not got, [(c.kind, sorted(c.owners)) for c in got]
    for _ in range(4):
        w.live(1)
        _pass(w, gw, 30)
        w.tick("slots.liveness")
    assert _ping(conn, gw) == ["pong"], "такт живости спросил шлюз о часах без перевода"


def test_a_steady_skew_is_written_once_and_wakes_nobody(w, gw):
    conn, _ = w.session(1)
    got: list[Commit] = []
    w.kernel.on_commit(got.append)
    gw.clock.turn(OFF)
    for _ in range(5):
        _pass(w, gw, 300)
        assert _ping(conn, gw) == ["pong"]
    gw.clock.turn(NEWS_S - 2)
    assert _ping(conn, gw) == ["pong"]
    assert [c.kind for c in got] == [COUNTERS], [(c.kind, sorted(c.owners)) for c in got]


def test_the_clock_of_the_server_moved_and_the_next_liveness_tick_asks(w, gw):
    conn, _ = w.session(1)
    w.clock.turn(-2 * SKEW_S)
    w.live(1)
    w.tick("slots.liveness")
    assert conn.take().kind == "ask"
    conn.send(gw.snap())
    assert _near(w, 2 * SKEW_S), _skew(w)
    w.clock.turn(2 * SKEW_S)
    w.live(1)
    w.tick("slots.liveness")
    assert conn.take().kind == "ask"
    conn.send(gw.snap())
    assert until(lambda: _skew(w) is None), _skew(w)


def test_a_gateway_out_of_touch_keeps_the_last_known_skew(w, gw):
    conn, _ = w.session(1)
    gw.clock.turn(OFF)
    _ping(conn, gw)
    conn.close()
    assert until(lambda: not w.slots.channel_alive(1))
    _pass(w, gw, 3600)
    assert _near(w, OFF)


def test_a_refused_write_keeps_the_session_and_the_next_word_repeats_it(w, gw, monkeypatch):
    conn, _ = w.session(1)
    state = _state(w)
    real, refused = state.put, []

    def put(name, value, slot=None):
        if name == KEY and not refused:
            refused.append(value)
            raise WriteBusy()
        return real(name, value, slot)

    monkeypatch.setattr(state, "put", put)
    gw.clock.turn(OFF)
    assert _ping(conn, gw) == ["pong"]
    assert refused and _skew(w) is None
    assert _ping(conn, gw) == ["pong"]
    assert _near(w, OFF), _skew(w)


def test_a_session_without_its_record_writes_nothing(w, gw):
    """Записи о сессии нет — слот снят или устройство в нём сменилось: часы прежнего шлюза новому не достаются."""
    conn, _ = w.session(1)
    store = w.built.api._ctx.store
    with store.tx(immediate=True):
        store.state.drop("gwlink_session", 1)
    gw.clock.turn(OFF)
    assert _ping(conn, gw) == ["pong"]
    assert _state(w).text(KEY, 1) is None
