"""Пробы своих голосующих: слепота своего зонда стороне лидера и отметка удержания."""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.quorum.model import PROBE_SOCK_RETRY_S
from tests5.reserve.qsock._own import H, R, RESEND_S, STEP, host_refused, lines, make, up, want_h, want_r, watched


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


# ── слепота своего зонда ─────────────────────────────────────────────────────
def test_tick_without_far_voter_is_blindness_every_tick():
    """Цена ошибки: зонда к её ответчику нет, а сторона лидера считает, что пробы уходят."""
    rig = make()
    rig.tick()
    rig.tick()
    assert rig.flags() == [False, False]
    rig.wants(want_r())
    rig.mark()
    rig.tick()
    rig.shift(1)
    rig.tick()
    assert rig.flags() == [False, False]


def test_sent_probe_says_it_left():
    rig = up(want_h())
    assert rig.flags() == [True]
    rig.mark()
    rig.tick()
    assert rig.flags() == []


def test_probe_without_socket_is_blindness_not_a_miss():
    """Проба не ушла из своего сокета: взгляд не меняется, досылки нет — следующая через интервал."""
    rig = make(want_h())
    rig.breaks("host.socket", host_refused())
    rig.tick()
    assert rig.flags() == [False] and rig.voters.view(H) == "new"
    assert rig.voters.seen(H).blind_s == 0
    rig.shift(5)
    assert rig.voters.seen(H).blind_s == 5
    rig.mark()
    rig.shift(STEP - 5 - 1)
    rig.turn()
    assert rig.count("net.send") == 0
    rig.shift(1)
    rig.turn()
    assert rig.count("net.send") == 1 and rig.flags() == [False]
    assert rig.voters.view(H) == "new"


@pytest.mark.parametrize("how", ["false", "raises"])
def test_probe_that_did_not_leave_is_blindness(how, caplog):
    rig = up(want_h())
    rig.settle(H)
    if how == "false":
        rig.net(H).send_out = False
    else:
        rig.breaks("net.send", OSError("DUMMY"))
    rig.mark()
    rig.shift(STEP)
    rig.turn()
    assert rig.flags() == [False] and rig.voters.view(H) == "see"
    rig.shift(STEP - 1)
    rig.turn()
    assert rig.count("net.send") == 1
    assert rig.voters.seen(H).blind_s == STEP - 1 and rig.voters.view(H) == "see"
    rig.shift(1)
    rig.turn()
    assert rig.count("net.send") == 2 and rig.flags() == [False, False]
    assert len(lines(caplog, "voter_send")) == (1 if how == "raises" else 0)


def test_clone_voter_probes_do_not_touch_blindness():
    rig = up(want_r())
    rig.mark()
    rig.settle(R)
    rig.net(R).send_out = False
    rig.shift(STEP)
    rig.turn()
    assert len(rig.net(R).tried) == 4
    assert rig.count("lead.probe_sent") == 0


def test_lead_refusal_does_not_stop_probes(caplog):
    rig = make(want_h())
    rig.breaks("lead.probe_sent")
    rig.tick()
    rig.seeing(H)
    assert len(rig.net(H).tried) == 3 and rig.count("lead.probe_sent") == 3
    assert len(lines(caplog, "voter_blind")) == 1
    rig.mends("lead.probe_sent")
    rig.reply(H)
    rig.turn()
    rig.shift(STEP)
    rig.turn()
    rig.breaks("lead.probe_sent")
    rig.reply(H)
    rig.turn()
    rig.shift(STEP)
    rig.turn()
    assert len(lines(caplog, "voter_blind")) == 2


def test_blindness_ends_with_reply_to_sent_probe():
    rig = make(want_h())
    rig.breaks("host.socket", host_refused())
    rig.tick()
    rig.mends("host.socket")
    rig.shift(PROBE_SOCK_RETRY_S)
    rig.tick()
    assert rig.flags() == [False, True]
    assert rig.voters.seen(H).blind_s == PROBE_SOCK_RETRY_S
    rig.reply(H)
    rig.turn()
    assert rig.voters.seen(H).blind_s == 0


# ── отметка удержания ────────────────────────────────────────────────────────
def planned(rig, name=H):
    """Плановая проба со взглядом `see`: срок пришёл, оборот её шлёт."""
    rig.mark()
    rig.shift(STEP)
    rig.turn()
    return rig.probes(name)[-1]


def test_hold_mark_is_asked_before_send_and_goes_into_probe():
    """Цена ошибки: отметка считается отправленной, а проба ушла без неё — лидер огорожен раньше срока."""
    rig = up(want_h())
    rig.settle(H)
    rig.voters.hold_by(rig.hold)
    p = planned(rig)
    assert rig.names("hold", "net.send") == ["hold", "net.send"]
    assert rig.args("hold") == [dict(now=rig.clock.monotonic())]
    assert p.w == "see" and p.h is True
    assert b'"h":1' in rig.net(H).tried[-1][0]


def test_hold_mark_is_not_asked_when_probe_view_is_not_see():
    rig = make(want_h())
    rig.voters.hold_by(rig.hold)
    rig.tick()
    rig.reply(H)
    rig.turn()
    rig.shift(RESEND_S)
    rig.turn()
    assert [p.w for p in rig.probes(H)] == ["new", "new"]
    rig.reply(H)
    rig.turn()
    rig.mark()
    rig.shift(RESEND_S)
    rig.turn()
    assert rig.probes(H)[-1].w == "sus" and rig.probes(H)[-1].h is False
    assert rig.count("hold") == 0


def test_hold_mark_is_not_asked_for_clone_voter():
    rig = up(want_r())
    rig.voters.hold_by(rig.hold)
    rig.settle(R)
    p = planned(rig, R)
    assert p.w == "see" and p.h is False
    assert [w for w, _ in rig.log if w == "hold"] == []


def test_hold_mark_refused_goes_without_it():
    rig = up(want_h())
    rig.settle(H)
    rig.voters.hold_by(rig.hold)
    rig.hold_out = False
    p = planned(rig)
    assert rig.count("hold") == 1 and p.w == "see" and p.h is False


def test_hold_mark_failure_sends_probe_without_it(caplog):
    rig = up(want_h())
    rig.settle(H)
    rig.voters.hold_by(rig.hold)
    rig.breaks("hold")
    for _ in range(2):
        p = planned(rig)
        assert p.w == "see" and p.h is False and rig.flags() == [True]
        rig.reply(H)
        rig.turn()
    assert len(lines(caplog, "voter_hold")) == 1


def test_no_hold_mark_until_named_and_after_taken_away():
    rig = up(want_h())
    rig.settle(H)
    assert planned(rig).h is False
    rig.reply(H)
    rig.turn()
    rig.voters.hold_by(rig.hold)
    assert planned(rig).h is True
    rig.reply(H)
    rig.turn()
    rig.voters.hold_by(None)
    p = planned(rig)
    assert p.w == "see" and p.h is False and rig.count("hold") == 0
