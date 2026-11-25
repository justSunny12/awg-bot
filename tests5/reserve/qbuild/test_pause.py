"""Плановая пауза лидера: слово `qpause` второму серверу и шлюзам, предел длины, сбои адресатов, остаток паузы
открывшейся сессии шлюза."""
from __future__ import annotations

import pytest

from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.words import QPause
from tests5.reserve.qbuild._units import codes, lines, make, watched


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def gw_words(word, *slots):
    return [(slot, "qpause", words.encode(word)) for slot in slots]


# ── отказы ───────────────────────────────────────────────────────────────────
def test_no_pair_nothing_is_said(caplog):
    rig = make()
    rig.st = None
    rig.pause.pause(60)
    assert rig.peer_said() == [] and rig.gw_said() == []
    assert rig.pause.opened() == ()
    assert codes(caplog) == []


def test_a_switched_off_quorum_says_nothing(caplog):
    rig = make()
    rig.put(active=False)
    rig.pause.pause(60)
    assert rig.peer_said() == [] and rig.gw_said() == []
    assert rig.pause.opened() == ()
    assert codes(caplog) == []


def test_a_failing_read_does_not_break_the_restart(caplog):
    """Цена ошибки: перезапуск службы срывается на слове, которое только предупреждает о нём."""
    rig = make()
    rig.breaks("st_part")
    rig.pause.pause(60)
    rig.pause.cancel()
    assert [a[1:] for a in lines(caplog, "qpause_failed")] == [("RuntimeError",), ("RuntimeError",)]
    assert rig.peer_said() == [] and rig.gw_said() == []


# ── слово и предел ───────────────────────────────────────────────────────────
def test_the_pause_is_told_to_the_other_server_and_the_gateways(caplog):
    rig = make()
    rig.pause.pause(60)
    word = QPause(l="a", until=rig.clock.clock.after(60), dur=60)
    assert rig.peer_said() == [word]
    assert rig.gw_said() == gw_words(word, 1, 2), "слово ушло не шлюзам состава"
    assert [a[1:] for a in lines(caplog, "qpause_out")] == [(60, 1, 2)]
    assert codes(caplog) == ["qpause_out"]


@pytest.mark.parametrize("over, cut", [(-1, -1), (0, 0), (1, 0)])
def test_the_pause_is_not_longer_than_the_digit_of_the_leader(over, cut):
    """Цена ошибки: голосующие молчат о пропавшем лидере дольше, чем лидер вправе просить."""
    rig = make()
    limit = rig.st.tm.pause_seconds
    rig.pause.pause(limit + over)
    word = QPause(l="a", until=rig.clock.clock.after(limit + cut), dur=limit + cut)
    assert rig.peer_said() == [word]
    assert rig.gw_said() == gw_words(word, 1, 2)


@pytest.mark.parametrize("seconds", [0, -5])
def test_a_pause_of_nothing_lifts_the_pause(seconds):
    rig = make()
    rig.pause.pause(60)
    rig.clock.shift(seconds=3)
    rig.pause.pause(seconds)
    word = QPause(l="a", until=rig.clock.moment(), dur=0)
    assert rig.peer_said()[1:] == [word]
    assert rig.gw_said()[2:] == gw_words(word, 1, 2)
    assert rig.pause.opened() == ()


def test_members_without_gateways_tell_only_the_other_server():
    rig = make()
    rig.put(members=("a", "b"))
    rig.pause.pause(60)
    assert len(rig.peer_said()) == 1
    assert rig.slots.calls_of("say") == []


# ── сбои адресатов ───────────────────────────────────────────────────────────
def test_no_session_with_the_other_server_does_not_stop_the_gateways(caplog):
    rig = make()
    rig.session_up = False
    rig.pause.pause(60)
    assert [slot for slot, _, _ in rig.gw_said()] == [1, 2]
    assert [a[1:] for a in lines(caplog, "qpause_out")] == [(60, 0, 2)]
    assert codes(caplog) == ["qpause_out"]


def test_a_failing_session_does_not_stop_the_gateways(caplog):
    rig = make()
    rig.breaks("say")
    rig.pause.pause(60)
    assert [slot for slot, _, _ in rig.gw_said()] == [1, 2]
    assert [a[1:] for a in lines(caplog, "qpause_say")] == [("RuntimeError",)]
    assert [a[1:] for a in lines(caplog, "qpause_out")] == [(60, 0, 2)]
    assert lines(caplog, "qpause_failed") == []


def test_a_failing_gateway_does_not_stop_the_next(caplog):
    rig = make()
    rig.gw_broken.add(1)
    rig.pause.pause(60)
    assert [slot for slot, _, _ in rig.gw_said()] == [1, 2]
    assert [a[1:] for a in lines(caplog, "qpause_gw")] == [("a1", "RuntimeError")]
    assert [a[1:] for a in lines(caplog, "qpause_out")] == [(60, 1, 1)]


def test_a_gateway_off_the_link_is_not_counted(caplog):
    rig = make()
    rig.gw_up = False
    rig.pause.pause(60)
    assert [a[1:] for a in lines(caplog, "qpause_out")] == [(60, 1, 0)]
    assert len(rig.pause.opened()) == 1, "шлюз не на связи не получит паузу при открытии сессии"


# ── память ───────────────────────────────────────────────────────────────────
def test_an_opened_session_gets_what_is_left_of_the_pause():
    """Цена ошибки: шлюз, открывший сессию посреди паузы, считает молчание лидера пропуском."""
    rig = make()
    rig.pause.pause(60)
    until = rig.clock.clock.after(60)
    assert rig.pause.opened() == (("qpause", words.encode(QPause(l="a", until=until, dur=60))),)
    rig.clock.shift(seconds=20.5)
    assert rig.pause.opened() == (("qpause", words.encode(QPause(l="a", until=until, dur=40))),)
    rig.clock.shift(seconds=39.5)
    assert rig.pause.opened() == ()
    rig.clock.shift(seconds=1)
    assert rig.pause.opened() == ()


def test_a_new_pause_replaces_the_old_one():
    rig = make()
    rig.pause.pause(60)
    rig.clock.shift(seconds=10)
    rig.pause.pause(30)
    until = rig.clock.clock.after(30)
    assert rig.pause.opened() == (("qpause", words.encode(QPause(l="a", until=until, dur=30))),)


def test_a_cancelled_pause_is_not_told_to_an_opened_session():
    rig = make()
    rig.pause.pause(60)
    rig.pause.cancel()
    assert rig.pause.opened() == ()


def test_cancel_without_a_pause_still_tells_everyone(caplog):
    rig = make()
    rig.pause.cancel()
    word = QPause(l="a", until=rig.clock.moment(), dur=0)
    assert rig.peer_said() == [word]
    assert rig.gw_said() == gw_words(word, 1, 2)
    assert [a[1:] for a in lines(caplog, "qpause_out")] == [(0, 1, 2)]


def test_cancel_with_the_quorum_off_says_nothing_and_forgets():
    rig = make()
    rig.pause.pause(60)
    said = (len(rig.peer_said()), len(rig.gw_said()))
    rig.put(active=False)
    rig.pause.cancel()
    assert (len(rig.peer_said()), len(rig.gw_said())) == said
    assert rig.pause.opened() == ()


def test_cancel_with_a_failing_read_still_forgets(caplog):
    rig = make()
    rig.pause.pause(60)
    rig.breaks("st_part")
    rig.pause.cancel()
    assert rig.pause.opened() == ()
    assert len(lines(caplog, "qpause_failed")) == 1


def test_forget_drops_the_pause():
    rig = make()
    rig.pause.pause(60)
    rig.pause.forget()
    assert rig.pause.opened() == ()


def test_an_opened_session_asks_no_neighbour():
    rig = make()
    rig.pause.pause(60)
    before = (len(rig.lead.calls), len(rig.session.calls), len(rig.slots.calls))
    assert len(rig.pause.opened()) == 1
    rig.clock.shift(seconds=61)
    assert rig.pause.opened() == ()
    assert (len(rig.lead.calls), len(rig.session.calls), len(rig.slots.calls)) == before
