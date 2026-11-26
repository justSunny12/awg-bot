"""Ответы на свои пробы, сроки машин и срок ожидания оборота. Сроки исполняет один `turn()` — без такта."""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.quorum.sock_model import DRAIN_MAX, REPLY_POLL_S
from awgbot.agent.wire.quorum.words import QView
from tests5.reserve.qsock._own import (H, INFO, R, REPLY_S, RESEND_N, RESEND_S, SPREAD, STEP, codes, host_refused,
                                       lines, make, up, want_h, want_r, watched)


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def seen_h():
    """Взгляд `see`; проба с ним только что ушла, ответа на неё нет."""
    rig = up(want_h())
    rig.seeing(H)
    return rig


# ── ответы ───────────────────────────────────────────────────────────────────
def test_two_replies_in_a_row_make_see_and_one_word(caplog):
    """Цена ошибки: вторая сторона не узнаёт, что её сервер снова виден, — либо узнаёт по одному ответу."""
    rig = up(want_h())
    born = rig.voters.seen(H).since
    rig.reply(H)
    rig.turn()
    assert rig.voters.view(H) == "new" and rig.said() == []
    rig.shift(RESEND_S)
    rig.turn()
    rig.reply(H)
    rig.turn()
    at = rig.moment()
    assert rig.voters.view(H) == "see" and at != born
    assert rig.said() == [QView(l="b", g=4, w="see", since=at, e=0, t="h", i=INFO)]
    assert rig.voters.seen(H).since == at
    assert lines(caplog, "voter_view") == [("voter_view", H, "see")]
    assert [p.w for p in rig.probes(H)] == ["new", "new", "see"]
    assert rig.net(H).tried[-1][2] == rig.clock.monotonic()


def test_garbage_and_long_datagram_pass_by(caplog):
    rig = up(want_h())
    before = codes(caplog)
    long = rig.reply(H).encode() + b" " * 512            # по форме, но длиннее потолка датаграммы
    rig.net(H).queue[:] = [b"junk", b"{" + b"x" * 600, long]
    rig.turn()
    assert rig.net(H).queue == [] and rig.voters.view(H) == "new"
    assert rig.voters.seen(H).last is None
    assert codes(caplog) == before


def test_reply_of_other_line_or_number_changes_nothing():
    rig = up(want_h())
    for alien in (dict(l="a"), dict(s=999)):
        rig.reply(H, **alien)
        rig.turn()
        rig.shift(RESEND_S)
        rig.turn()
    assert rig.voters.view(H) == "new" and rig.said() == []
    assert rig.voters.seen(H).last is None


def test_reply_with_greater_epoch_is_adopted(caplog):
    rig = up(want_h())
    rig.reply(H, e=7)
    rig.turn()
    assert rig.voters.seen(H).epoch == 7
    assert lines(caplog, "voter_epoch") == [("voter_epoch", H, 7)]
    rig.shift(RESEND_S)
    rig.turn()
    assert rig.probes(H)[-1].e == 7


def test_one_turn_reads_no_more_than_the_limit():
    rig = up(want_h())
    rig.net(H).queue += [b"junk"] * (DRAIN_MAX + 1)
    rig.mark()
    rig.turn()
    assert rig.count("net.recv") == DRAIN_MAX and len(rig.net(H).queue) == 1
    assert rig.args("net.recv")[0]["timeout"] == 0


def test_failed_read_leaves_the_other_interface(caplog):
    rig = up(want_h(), want_r())
    rig.breaks(f"net.recv:{R}", OSError("DUMMY"))
    rig.seeing(H)
    assert len(lines(caplog, "voter_recv")) == 1 and lines(caplog, "voter_recv")[0][1] == R
    assert rig.voters.view(R) != "see"


def test_clone_voter_says_no_word_on_the_pair_channel(caplog):
    """Цена ошибки: второй стороне уходит взгляд о клоне, приёмника у которого там нет; строка журнала — как у
    голосующего о сервере."""
    rig = up(want_r())
    rig.seeing(R)
    assert rig.said() == []
    assert lines(caplog, "voter_view") == [("voter_view", R, "see")]


# ── сроки от `see` ───────────────────────────────────────────────────────────
def test_missing_reply_makes_sus_without_a_word(caplog):
    rig = seen_h()
    rig.shift(REPLY_S - 1)
    rig.turn()
    assert rig.voters.view(H) == "see"
    rig.shift(1)
    rig.turn()
    assert rig.voters.view(H) == "sus" and len(rig.said()) == 1
    assert [a[2] for a in lines(caplog, "voter_view")] == ["see", "sus"]


def test_resend_goes_in_its_term_with_sus():
    rig = seen_h()
    n = len(rig.net(H).tried)
    rig.shift(RESEND_S - 1)
    rig.turn()
    assert len(rig.net(H).tried) == n
    rig.shift(1)
    rig.turn()
    assert len(rig.net(H).tried) == n + 1 and rig.probes(H)[-1].w == "sus"


def test_no_reply_after_all_resends_makes_uns_and_a_word():
    """Цена ошибки: кандидат второй стороны не получает повода открыть опрос, когда её сервер пропал."""
    rig = seen_h()
    for _ in range(REPLY_S + RESEND_N * RESEND_S - 1):
        rig.shift(1)
        rig.turn()
    assert rig.voters.view(H) == "sus" and len(rig.said()) == 1
    rig.shift(1)
    rig.turn()
    assert rig.voters.view(H) == "uns"
    assert rig.said()[-1] == QView(l="b", g=4, w="uns", since=rig.moment(), e=0, t="h", i=None)
    assert len(rig.said()) == 2 and len(rig.net(H).tried) == 3 + RESEND_N


def test_reply_to_resend_returns_see_with_a_word():
    rig = seen_h()
    rig.shift(REPLY_S)
    rig.turn()
    rig.shift(RESEND_S - REPLY_S)
    rig.turn()
    n = len(rig.net(H).tried)
    rig.reply(H)
    rig.turn()
    assert rig.voters.view(H) == "see"
    assert [w.w for w in rig.said()] == ["see", "see"]
    assert len(rig.net(H).tried) == n + 1 and rig.probes(H)[-1].w == "see"


def test_planned_probe_goes_in_its_term_with_spread():
    rig = up(want_h())
    rig.settle(H)
    n = len(rig.net(H).tried)
    rig.shift(STEP - 1)
    rig.turn()
    assert len(rig.net(H).tried) == n
    rig.shift(1)
    rig.turn()
    assert len(rig.net(H).tried) == n + 1 and rig.probes(H)[-1].w == "see"
    assert set(rig.spreads) == {SPREAD} and len(rig.spreads) == n + 1


def test_unsaid_word_is_not_repeated():
    rig = up(want_h())
    rig.say_out = False
    rig.settle(H)
    rig.shift(1)
    rig.turn()
    rig.tick()
    assert len(rig.said()) == 1


def test_failed_word_does_not_stop_the_turn(caplog):
    rig = up(want_h())
    rig.breaks("session.said")
    rig.seeing(H)
    assert len(rig.net(H).tried) == 3 and rig.probes(H)[-1].w == "see"
    assert len(lines(caplog, "voter_say")) == 1


# ── срок ожидания оборота ────────────────────────────────────────────────────
def test_wait_without_voters_is_none():
    rig = make()
    rig.tick()
    assert rig.voters.wait_s() is None


def test_wait_while_reply_is_expected_is_short():
    rig = up(want_h())
    assert rig.voters.wait_s() == REPLY_POLL_S


def test_wait_after_reply_is_until_planned_probe():
    rig = up(want_h())
    rig.settle(H)
    assert rig.voters.wait_s() == pytest.approx(STEP)
    rig.shift(STEP - 1)
    assert rig.voters.wait_s() == pytest.approx(1)
    rig.shift(1)
    assert rig.voters.wait_s() == 0
    rig.shift(1)
    assert rig.voters.wait_s() == 0


def test_wait_without_socket_is_until_next_probe():
    """Проба не ушла — ответа ждать неоткуда: короткий шаг ожидания не действует."""
    rig = make(want_h())
    rig.breaks("host.socket", host_refused())
    rig.tick()
    assert rig.voters.wait_s() == pytest.approx(STEP)
