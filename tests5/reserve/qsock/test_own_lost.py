"""Сокет своего зонда, чей шов бросает раз за разом: закрытие и открытие заново по сроку повтора."""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.quorum.model import PROBE_SOCK_RETRY_S
from tests5.reserve.qsock._own import H, lines, up, want_h, watched


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def shots(rig, n):
    """Обороты по секунде, пока у зонда не наберётся ещё `n` попыток отправки; после последней часы не идут."""
    goal = len(rig.net(H).tried) + n
    for _ in range(200):
        if len(rig.net(H).tried) >= goal:
            return
        rig.shift(1)
        rig.turn()
    raise AssertionError("попыток отправки меньше ожидаемого")


def lost_now(rig, caplog, times=1):
    net = rig.net(H)
    assert net.closes == times and net.fd is None
    assert lines(caplog, "voter_sock_lost") == [("voter_sock_lost", H)] * times


def opens_exactly_in_term(rig):
    """Как после отказа открытия: до срока повтора такт сокет не трогает, ровно в срок — открывает."""
    rig.mark()
    rig.shift(PROBE_SOCK_RETRY_S - 1)
    rig.tick()
    assert rig.count("host.socket") == 0 and rig.net(H).fd is None
    rig.shift(1)
    rig.tick()
    assert rig.count("host.socket") == 1 and rig.net(H).fd is not None


def intact(rig, caplog):
    assert rig.net(H).closes == 0 and rig.net(H).fd is not None
    assert lines(caplog, "voter_sock_lost") == []


def test_two_send_errors_then_success_keep_the_socket(caplog):
    """Счёт — подряд: удача между сбоями начинает его заново, сколько бы сбоев ни набралось всего."""
    rig = up(want_h())
    for _ in range(2):
        rig.breaks("net.send", OSError("DUMMY"), times=2)
        shots(rig, 2)
        assert rig.net(H).fd is not None
        shots(rig, 1)
        assert rig.flags()[-1] is True
    intact(rig, caplog)


def test_three_send_errors_in_a_row_reopen_the_socket_in_term(caplog):
    """Цена ошибки: пространство зондов пересоздано — сокет смотрит в прежнее, и зонд слеп до перезапуска задачи."""
    rig = up(want_h())
    rig.breaks("net.send", OSError("DUMMY"), times=3)
    shots(rig, 3)
    lost_now(rig, caplog)
    assert rig.flags()[-1] is False
    opens_exactly_in_term(rig)
    assert len(lines(caplog, "voter_sock_open")) == 2
    # строка — на каждое такое закрытие
    rig.breaks("net.send", OSError("DUMMY"), times=3)
    shots(rig, 3)
    lost_now(rig, caplog, times=2)


def test_three_recv_errors_in_a_row_reopen_the_socket_in_term(caplog):
    rig = up(want_h())
    rig.breaks("net.recv", OSError("DUMMY"), times=3)
    for _ in range(2):
        rig.turn()
    intact(rig, caplog)
    rig.turn()
    lost_now(rig, caplog)
    opens_exactly_in_term(rig)


def test_two_recv_errors_then_clean_read_keep_the_socket(caplog):
    rig = up(want_h())
    for _ in range(2):
        rig.breaks("net.recv", OSError("DUMMY"), times=2)
        for _ in range(3):                               # третье чтение — без исключения: пусто
            rig.turn()
    intact(rig, caplog)


def test_send_and_recv_errors_are_counted_apart(caplog):
    rig = up(want_h())
    rig.breaks("net.send", OSError("DUMMY"), times=2)
    shots(rig, 2)
    rig.breaks("net.recv", OSError("DUMMY"), times=2)
    for _ in range(2):
        rig.turn()
    intact(rig, caplog)


def test_unsent_without_exception_keeps_the_socket(caplog):
    """Ответ «не ушла» — слепота, о которой сторона лидера уже знает; сокет при этом жив."""
    rig = up(want_h())
    rig.net(H).send_out = False
    shots(rig, 4)
    assert rig.flags()[-3:] == [False] * 3
    intact(rig, caplog)
