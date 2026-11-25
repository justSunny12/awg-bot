"""Чтения и входы своих голосующих стороне кандидата; входы не перемешивают пробы и слова."""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.reserve.quorum.sock_model import REPLY_POLL_S, OwnSeen
from tests5.reserve.qsock._own import (H, R, REPLY_S, RESEND_N, RESEND_S, STEP, lines, make, up, want_h, want_r,
                                       watched)


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def unseen(rig):
    """От `see` до `uns`: ответов нет все досылки."""
    rig.seeing(H)
    for _ in range(REPLY_S + RESEND_N * RESEND_S):
        rig.shift(1)
        rig.turn()
    assert rig.voters.view(H) == "uns"


def test_reads_of_a_voter():
    rig = up(want_h(), want_r())
    assert rig.voters.names() == (R, H)
    born = rig.moment()
    assert rig.voters.seen(H) == OwnSeen(name=H, l="b", target="h", view="new", since=born, epoch=0, last=None,
                                         blind_s=0)
    rig.shift(1)
    rig.settle(H)
    s = rig.voters.seen(H)
    assert (s.view, s.since, s.epoch, s.blind_s) == ("see", rig.moment(), 0, 0)
    assert s.last is not None and s.last.i.hs == 3 and s.last.s == rig.probes(H)[-1].s
    r = rig.voters.seen(R)
    assert (r.name, r.l, r.target, r.view) == (R, "a", "r", rig.voters.view(R))


def test_epoch_in_goes_into_next_probe():
    rig = up(want_h())
    rig.settle(H)
    assert rig.voters.epoch_in(H, 5) is True
    rig.shift(STEP)
    rig.turn()
    assert rig.probes(H)[-1].e == 5 and rig.voters.seen(H).epoch == 5
    assert rig.voters.epoch_in(H, 3) is False
    assert rig.voters.seen(H).epoch == 5


def test_raise_to_and_rollback():
    rig = up(want_h())
    assert rig.voters.raise_to(H, 12) is True
    assert rig.voters.seen(H).epoch == 12
    assert rig.voters.rollback(H) is True
    assert rig.voters.seen(H).epoch == 0
    assert rig.voters.rollback(H) is False


def test_restart_from_uns_starts_view_anew(caplog):
    rig = up(want_h())
    unseen(rig)
    was = rig.voters.seen(H).since
    rig.shift(2)
    assert rig.voters.restart(H) is True
    assert rig.voters.view(H) == "new"
    assert rig.voters.seen(H).since == rig.moment() != was
    assert lines(caplog, "voter_restart") == [("voter_restart", H)]


def test_restart_drops_the_wait_for_reply():
    """Цена ошибки: взгляд начат заново, а оборот до срока прежнего ответа частит коротким шагом впустую."""
    rig = up(want_h())
    unseen(rig)
    for _ in range(60):
        if rig.voters.wait_s() == REPLY_POLL_S:
            break
        rig.shift(1)
        rig.turn()
    assert rig.voters.wait_s() == REPLY_POLL_S           # проба ушла, её ответа ждут
    rig.net(H).send_out = False                          # проба нового взгляда не уйдёт: ждать ответа не на что
    assert rig.voters.restart(H) is True
    rig.turn()
    assert rig.voters.wait_s() > REPLY_POLL_S


def test_restart_at_see_changes_nothing(caplog):
    rig = up(want_h())
    rig.settle(H)
    was = rig.voters.seen(H).since
    rig.shift(1)
    assert rig.voters.restart(H) is False
    assert rig.voters.view(H) == "see" and rig.voters.seen(H).since == was
    assert lines(caplog, "voter_restart") == []


def test_pause_holds_off_uns():
    rig = up(want_h())
    rig.seeing(H)
    assert rig.voters.pause("b", 30) is True
    for _ in range(REPLY_S + RESEND_N * RESEND_S + 1):
        rig.shift(1)
        rig.turn()
    assert rig.voters.view(H) != "uns"
    assert rig.voters.pause("a", 30) is False


def test_entries_without_voter_do_nothing():
    rig = make()
    rig.tick()
    v = rig.voters
    assert (v.epoch_in(H, 5), v.raise_to(H, 5), v.rollback(H), v.restart(H), v.pause("b", 30)) == (False,) * 5
    assert (v.seen(H), v.names(), v.view(H)) == (None, (), None)
    rig.wants(want_r())
    rig.tick()
    assert v.pause("b", 30) is False and v.pause("a", 30) is False
    assert (v.epoch_in(H, 5), v.raise_to(H, 5), v.rollback(H), v.restart(H)) == (False,) * 4


def test_entries_do_not_interleave():
    """Цена ошибки: такт шлёт пробу и слово посреди чужого входа — слова о взгляде приходят не в том порядке."""
    rig = up(want_h())
    rig.reply(H)
    rig.turn()
    rig.shift(RESEND_S)
    rig.turn()
    rig.reply(H)
    inside, release, done = threading.Event(), threading.Event(), threading.Event()
    rig.on_say = lambda: (inside.set(), release.wait(30))
    first = threading.Thread(target=rig.turn, daemon=True)
    first.start()
    assert inside.wait(30), "первый вход не дошёл до слова"
    rig.on_say = None
    rig.shift(STEP + REPLY_S + RESEND_N * RESEND_S)      # второму входу есть что слать: и пробу, и слово
    rig.mark()
    second = threading.Thread(target=lambda: (rig.tick(), done.set()), daemon=True)
    second.start()
    # вход целиком под одним замком: пока первый стоит на слове, он занят и второй не кончается
    assert rig.voters.order.acquire(blocking=False) is False
    assert not done.wait(0.2)
    assert rig.names("net.send", "session.say", "lead.st_part") == []
    release.set()
    first.join(30)
    assert done.wait(30), "второй вход не дождался первого"
    second.join(30)
    assert rig.names("session.said", "lead.st_part")[:2] == ["session.said", "lead.st_part"]
    assert rig.count("net.send") >= 1
