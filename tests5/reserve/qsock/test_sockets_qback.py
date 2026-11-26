"""Оборот долгой задачи сокетов кворума: третья дверь — сторона кандидата своей линии в отъезде.

Цена ошибки: срок машины кандидата своей линии ждёт шага оборота — решение «забираю своих» опаздывает; её сбой
отменяет срок лидера либо пишет строку журнала каждый оборот.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.reserve.quorum.sock_model import POLL_S

from ._make import LOGGER, lines, make


@pytest.fixture(autouse=True)
def _journal(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)


class _Door:
    """Подставная сторона: срок, отказ оборота, вызовы — в общий журнал стенда под своим именем."""

    def __init__(self, rig, name, wait=None):
        self.rig, self.name, self.wait, self.fail = rig, name, wait, None

    def wait_s(self):
        self.rig.log.append((self.name + ".wait_s", {}))
        return self.wait

    def due(self):
        self.rig.log.append((self.name + ".due", {}))
        if self.fail is not None:
            raise self.fail


@pytest.mark.parametrize("lead_wait, cand_wait, qback_wait, want", [
    (0.7, None, 0.2, 0.2),
    (0.2, None, 0.7, 0.2),
    (0.7, 0.5, 0.3, 0.3),
    (0.7, 0.3, 0.5, 0.3),
    (None, None, 0.3, 0.3),
    (0.7, None, None, 0.7),
    (None, None, None, POLL_S),
    (None, None, 5, POLL_S),
    (None, None, -1, 0),
])
def test_the_term_of_the_third_door_shortens_the_wait(lead_wait, cand_wait, qback_wait, want):
    rig = make(voters=False)
    rig.lead_wait = lead_wait
    rig.sockets.cand_by(_Door(rig, "cand", cand_wait))
    rig.sockets.qback_by(_Door(rig, "qback", qback_wait))
    rig.spin()
    assert rig.waits() == [want]


def test_the_third_door_turns_after_the_candidate_in_every_turn():
    rig = make()
    rig.sockets.qback_by(_Door(rig, "qback"))
    rig.sockets.cand_by(_Door(rig, "cand"))
    rig.spin()
    rig.spin()
    order = ["dgram.recv", "voters.turn", "lead.due", "cand.due", "qback.due"]
    assert rig.names(*order) == order * 2


def test_the_third_door_turns_without_the_candidate():
    rig = make()
    rig.sockets.qback_by(_Door(rig, "qback", 0.3))
    rig.spin()
    assert rig.names("lead.due", "qback.due") == ["lead.due", "qback.due"] and rig.waits() == [0.3]


def test_a_failed_third_door_is_told_once_and_cancels_nothing(caplog):
    rig = make()
    door = _Door(rig, "qback", 0)
    door.fail = RuntimeError("DUMMY")
    rig.sockets.cand_by(_Door(rig, "cand"))
    rig.sockets.qback_by(door)
    for _ in range(3):
        rig.spin()
    assert [line[1:] for line in lines(caplog, "sock_turn")] == [("qback", "RuntimeError")]
    assert rig.count("lead.due") == 3 and rig.count("cand.due") == 3 and rig.count("voters.turn") == 3
    assert rig.waits() == [0, POLL_S, POLL_S], "после сбойного оборота срок у соседей не берётся"
    door.fail = None
    rig.spin()
    rig.mark()
    rig.spin()
    assert rig.count("qback.wait_s") == 1 and rig.count("qback.due") == 1
    door.fail = RuntimeError("DUMMY")
    rig.spin()
    assert [line[1] for line in lines(caplog, "sock_turn")] == ["qback", "qback"], "новый эпизод сбоя назван снова"


def test_a_failed_candidate_does_not_cancel_the_third_door(caplog):
    rig = make()
    cand = _Door(rig, "cand")
    cand.fail = RuntimeError("DUMMY")
    rig.sockets.cand_by(cand)
    rig.sockets.qback_by(_Door(rig, "qback"))
    rig.spin()
    assert rig.count("qback.due") == 1
    assert [line[1] for line in lines(caplog, "sock_turn")] == ["cand"]


def test_a_failed_wait_of_the_third_door_is_a_failed_wait_step(caplog):
    rig = make()

    class Broken(_Door):
        def wait_s(self):
            raise RuntimeError("DUMMY")

    rig.sockets.qback_by(Broken(rig, "qback"))
    rig.spin()
    assert rig.waits() == [POLL_S] and rig.count("qback.due") == 1
    assert [line[1] for line in lines(caplog, "sock_turn")] == ["wait"]


def test_the_third_door_taken_off_is_not_called():
    rig = make()
    rig.sockets.qback_by(_Door(rig, "qback", 0))
    rig.sockets.qback_by(None)
    rig.lead_wait = 0.4
    rig.spin()
    assert rig.waits() == [0.4] and rig.count("qback.wait_s") == 0 and rig.count("qback.due") == 0
