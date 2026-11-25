"""Долгая задача сокетов кворума: остановка, закрытие, повторный запуск; лишение кворума оборотами без такта.

Цена ошибки: задача не выходит по остановке, и процесс ждёт её до предела; сокет ответчика переживает задачу;
лишение кворума ждёт очередного такта, и лидер пишет дольше, чем кандидату обещано цифрами.
"""
from __future__ import annotations

import logging
import threading

import pytest

from awgbot.agent.reserve.quorum.dgram import HostDgram
from tests5.reserve.qlead import _make as lead_make

from ._make import LOGGER, Stop, codes, host_refused, make

T = lead_make.T


@pytest.fixture(autouse=True)
def _journal(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)


def test_run_returns_after_the_stop_and_closes_both_halves():
    """Цена ошибки: сокеты остаются открытыми после остановки задачи."""
    rig = make()
    rig.sockets.run(Stop(turns=3))
    assert rig.count("dgram.recv") == 3 and rig.count("lead.due") == 3
    assert rig.count("dgram.close") == 1 and rig.count("voters.close") == 1


def test_run_without_voters_closes_the_responder():
    """Цена ошибки: задача без половины своих голосующих падает на выходе."""
    rig = make(voters=False)
    rig.sockets.run(Stop(turns=2))
    assert rig.count("dgram.recv") == 2 and rig.count("dgram.close") == 1


@pytest.mark.parametrize("what, other", [("voters.close", "dgram.close"), ("dgram.close", "voters.close")])
def test_failed_close_of_one_half_does_not_skip_the_other(what, other):
    """Цена ошибки: сбой закрытия одной половины оставляет сокеты второй открытыми."""
    rig = make()
    rig.breaks(what)
    rig.sockets.run(Stop(turns=1))
    assert rig.count(what) == 1 and rig.count(other) == 1


def test_second_run_opens_the_socket_again_at_once(caplog):
    """Цена ошибки: перезапущенная задача секунды стоит без ответчика."""
    rig = make()
    rig.sockets.run(Stop(turns=3))
    assert rig.count("host.socket") == 1
    rig.sockets.run(Stop(turns=1))
    assert rig.count("host.socket") == 2 and rig.count("lead.st_part") == 2
    assert codes(caplog) == ["resp_open", "resp_open"]
    assert rig.count("dgram.close") == 2


def test_real_thread_leaves_within_the_stop_term():
    """Цена ошибки: остановка процесса ждёт задачу до предела и рвёт её посреди оборота."""
    rig = make(dgram=HostDgram())
    rig.breaks("host.socket", host_refused())
    stop = threading.Event()
    thread = threading.Thread(target=rig.sockets.run, args=(stop,), daemon=True)
    thread.start()
    assert rig.turned.wait(5), "первый оборот не прошёл"
    stop.set()
    thread.join(3)
    assert not thread.is_alive()
    assert rig.count("voters.close") == 1


def test_quorum_loss_fences_exactly_at_the_term_by_turns_alone(tmp_path):
    """Цена ошибки: лишение ждёт очередного такта, и лидер пишет дольше, чем кандидату обещано цифрами."""
    side = lead_make.make(tmp_path).lead()
    rig = make(lead=side.side, clock=side.clock, voters=False)
    rig.on_recv = lambda t: side.clock.shift(seconds=t) if t > 0 else None    # время идёт, пока шов ждёт пробу
    start = side.clock.monotonic()
    term = T.yes_window_s + T.down_s
    for _ in range(4 * term):
        if side.clock.monotonic() - start >= term - 1:
            break
        rig.spin()
    assert side.clock.monotonic() - start == term - 1 and side.state() == "leading", "за секунду до срока"
    rig.spin()
    at = side.clock.moment()
    assert side.clock.monotonic() - start == term
    assert side.state() == "fenced" and side.data().fenced.since == at
    assert rig.count("host.socket") == 1, "сокет ответчика открыт по разделу настоящей стороны"
