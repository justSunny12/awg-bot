"""Сокеты своих зондов: открытие с повтором, срок повтора, закрытие вместе с долгой задачей."""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.quorum.model import PROBE_SOCK_RETRY_S
from tests5.reserve.qsock._own import (H, KEYS, PROBE_H, R, STEP, host_refused, lines, make, up, want_h, want_r,
                                       watched)


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def test_refused_socket_is_tried_twice_then_after_the_term(caplog):
    """Цена ошибки: отказ службы хоста повторяется каждым тактом — либо не повторяется вовсе, и зонд слеп навсегда."""
    rig = make(want_h())
    rig.breaks("host.socket", host_refused())
    rig.tick()
    assert rig.count("host.socket") == 2 and rig.count("net.adopt") == 0
    assert [a[1] for a in lines(caplog, "voter_sock")] == [H]
    rig.mark()
    rig.shift(PROBE_SOCK_RETRY_S - 1)
    rig.tick()
    assert rig.count("host.socket") == 0
    rig.shift(1)
    rig.tick()
    assert rig.count("host.socket") == 2
    assert len(lines(caplog, "voter_sock")) == 1


def test_retry_at_once_opens_socket_without_a_line(caplog):
    """Адрес интерфейса встаёт следом за ответом подъёма зонда: первый отказ — ещё не отказ."""
    rig = make(want_h())
    rig.breaks("host.socket", host_refused(), times=1)
    rig.tick()
    assert rig.count("host.socket") == 2 and rig.count("net.adopt") == 1
    assert rig.net(H).fd is not None and rig.flags() == [True]
    assert lines(caplog, "voter_sock") == [] and len(lines(caplog, "voter_sock_open")) == 1


def test_adopt_failure_is_a_refusal(caplog):
    rig = make(want_h())
    rig.breaks("net.adopt", OSError("DUMMY"))
    rig.tick()
    assert rig.count("host.socket") == 2 and rig.count("net.adopt") == 2
    assert len(lines(caplog, "voter_sock")) == 1
    rig.mark()
    rig.shift(PROBE_SOCK_RETRY_S - 1)
    rig.tick()
    assert rig.count("host.socket") == 0
    rig.mends("net.adopt")
    rig.shift(1)
    rig.tick()
    assert rig.net(H).fd is not None


def test_refusal_line_once_per_episode(caplog):
    rig = make(want_h())
    rig.breaks("host.socket", host_refused())
    for _ in range(3):
        rig.tick()
        rig.shift(PROBE_SOCK_RETRY_S)
    assert rig.count("host.socket") == 6 and len(lines(caplog, "voter_sock")) == 1
    rig.mends("host.socket")
    rig.tick()
    assert len(lines(caplog, "voter_sock_open")) == 1
    rig.voters.close()
    rig.breaks("host.socket", host_refused())
    rig.tick()
    assert len(lines(caplog, "voter_sock")) == 2


def test_refusal_of_one_interface_leaves_the_other(caplog):
    rig = make(want_h(), want_r())
    rig.breaks(f"host.socket:{PROBE_H}", host_refused())
    rig.tick()
    assert rig.net(H).fd is None and rig.net(R).fd is not None
    assert [a[1] for a in lines(caplog, "voter_sock")] == [H]
    assert [a[1] for a in lines(caplog, "voter_sock_open")] == [R]
    assert rig.probes(R)[0].w == "new" and rig.net(R).tried[0][0]


def test_close_shuts_every_socket_and_keeps_views():
    """Долгая задача кончилась: сокеты закрыты, набранный взгляд цел, такт открывает сокеты сразу."""
    rig = up(want_h(), want_r())
    rig.seeing(H)
    rig.mark()
    rig.voters.close()
    assert rig.count("net.close") == 2 and all(n.fd is None for n in rig.nets)
    assert rig.voters.view(H) == "see" and rig.voters.view(R) is not None
    assert rig.voters.names() == (R, H)
    rig.mark()
    rig.tick()
    assert rig.count("host.socket") == 2 and all(n.fd is not None for n in rig.nets)
    assert len(rig.nets) == 2


def test_close_drops_retry_term():
    rig = make(want_h())
    rig.breaks("host.socket", host_refused())
    rig.tick()
    rig.voters.close()
    rig.mends("host.socket")
    rig.mark()
    rig.tick()
    assert rig.count("host.socket") == 1 and rig.net(H).fd is not None


def test_journal_never_carries_probe_keys(caplog):
    """Цена ошибки: закрытый ключ зонда в журнале службы."""
    rig = make(want_h(), want_r())
    rig.breaks("host.socket", host_refused("DUMMY"), times=3)
    rig.breaks("session.peer_st")
    rig.breaks("lead.probe_sent")
    rig.tick()
    rig.shift(PROBE_SOCK_RETRY_S)
    rig.tick()
    rig.seeing(R)
    rig.breaks("net.send", OSError("DUMMY"))
    rig.breaks("net.recv", OSError("DUMMY"))
    rig.shift(STEP)
    rig.tick()
    rig.wants()
    rig.tick()
    assert len(KEYS) == 6 and len(caplog.records) > 8
    assert not [k for k in KEYS if k in caplog.text]
