"""Оборот долгой задачи сокетов кворума: срок ожидания, порядок шагов, сбой шага.

Цена ошибки: оборот ждёт пробу дольше срока машины лидера — лишение кворума опаздывает; сбой одного шага отменяет
остальные или роняет задачу; срок, который не удаётся исполнить, крутит поток без пауз.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.reserve.quorum.sock_model import POLL_S, REPLY_POLL_S
from awgbot.agent.wire.quorum.addrs import node_addr

from ._make import LOGGER, SRC_PORT, lines, make, reply_to

ABSENT = "absent"                                    # половины своих голосующих нет
STEPS = [("lead.wait_s", "wait"), ("voters.wait_s", "wait"), ("dgram.recv", "resp"), ("voters.turn", "voter"),
         ("lead.due", "due")]
BODY = ("dgram.recv", "voters.turn", "lead.due")


@pytest.fixture(autouse=True)
def _journal(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)


@pytest.mark.parametrize("lead_wait, voters_wait, want", [
    (None, ABSENT, POLL_S),
    (0.4, ABSENT, 0.4),
    (0, ABSENT, 0),
    (5, ABSENT, POLL_S),
    (-1, ABSENT, 0),
    (0.7, 0.2, 0.2),
    (0.2, 0.7, 0.2),
    (None, 0.3, 0.3),
    (0.7, None, 0.7),
    (None, None, POLL_S),
])
def test_turn_waits_no_longer_than_the_nearest_term(lead_wait, voters_wait, want):
    """Цена ошибки: срок машины лидера или своего голосующего исполняется с опозданием на шаг оборота."""
    rig = make(voters=voters_wait != ABSENT)
    rig.lead_wait = lead_wait
    if voters_wait != ABSENT:
        rig.voters_wait = voters_wait
    rig.spin()
    assert rig.waits() == [want]


def _terms(side: str, terms: list[float]) -> list[float]:
    """Сроки ожидания оборотов, когда сторона `side` оборот за оборотом отдаёт сроки `terms`, а вторая — «нечего»."""
    rig = make()
    for term in terms:
        if side == "lead":
            rig.lead_wait = term
        else:
            rig.voters_wait = term
        rig.spin()
    assert rig.fail == {} and rig.stop.waits == [], "обороты шли без сбоев"
    return rig.waits()


@pytest.mark.parametrize("side", ["lead", "voters"])
def test_term_that_came_once_is_not_waited(side):
    """Цена ошибки: срок машины пришёл, а оборот ждёт на ответчике — лишение кворума опаздывает."""
    assert _terms(side, [0]) == [0]


@pytest.mark.parametrize("side", ["lead", "voters"])
def test_zero_term_that_does_not_go_away_is_waited_from_the_second_turn(side):
    """Цена ошибки: сосед, чей срок остаётся на «сейчас», крутит поток без пауз и без единого сбоя."""
    assert _terms(side, [0, 0, 0]) == [0, REPLY_POLL_S, REPLY_POLL_S]


@pytest.mark.parametrize("side", ["lead", "voters"])
def test_nonzero_term_starts_the_count_of_zero_turns_anew(side):
    """Цена ошибки: срок, пришедший после обычного ожидания, исполняется с опозданием."""
    assert _terms(side, [0, 0.4, 0]) == [0, 0.4, 0]


def test_zero_terms_of_both_sides_in_turn_count_as_one_run():
    """Цена ошибки: два соседа, по очереди отдающие ноль, крутят поток без пауз."""
    rig = make()
    rig.lead_wait, rig.voters_wait = 0, 0.7
    rig.spin()
    rig.lead_wait, rig.voters_wait = 0.7, 0
    rig.spin()
    assert rig.waits() == [0, REPLY_POLL_S]


def test_steps_go_in_the_order_of_the_turn():
    """Цена ошибки: срок лидера исполняется раньше, чем дошедшая проба попала в счёт."""
    rig = make()
    rig.spin()
    assert rig.names("lead.wait_s", "voters.wait_s", *BODY) == ["lead.wait_s", "voters.wait_s", *BODY]


def test_leader_term_and_voters_run_every_turn_with_or_without_a_datagram():
    """Цена ошибки: без проб срок лишения кворума некому исполнить."""
    rig = make()
    rig.spin()
    assert rig.count("lead.due") == 1 and rig.count("voters.turn") == 1 and rig.count("dgram.send") == 0
    p = rig.probe("a1")
    rig.spin()
    assert rig.count("lead.due") == 2 and rig.count("voters.turn") == 2
    assert rig.sent() == [(reply_to(p).encode(), (node_addr("a", "a1"), SRC_PORT))]
    assert rig.names(*BODY, "lead.probe_in")[-4:] == ["dgram.recv", "lead.probe_in", "voters.turn", "lead.due"]


def test_turn_without_voters_runs_the_responder_and_the_leader_term():
    """Цена ошибки: оборот без половины своих голосующих падает и не отвечает на пробы."""
    rig = make(voters=False)
    rig.lead_wait = 0.7
    p = rig.probe("a1")
    rig.spin()
    assert rig.waits() == [0.7] and rig.count("lead.due") == 1
    assert rig.sent() == [(reply_to(p).encode(), (node_addr("a", "a1"), SRC_PORT))]


@pytest.mark.parametrize("what, step", STEPS)
def test_failed_step_does_not_cancel_the_rest_of_the_turn(caplog, what, step):
    """Цена ошибки: сбой своего голосующего оставляет лидера без срока лишения."""
    rig = make()
    rig.breaks(what)
    rig.spin()
    for other in BODY:
        assert rig.count(other) == 1, other
    assert [line[1:] for line in lines(caplog, "sock_turn")] == [(step, "RuntimeError")]
    assert rig.stop.waits == ([POLL_S] if what == "dgram.recv" else []), "пауза — только когда ожидания могло не быть"


@pytest.mark.parametrize("what, step", STEPS)
def test_turn_after_a_failed_one_waits_the_whole_step(what, step):
    """Цена ошибки: срок машины, который не удаётся исполнить, крутит поток без пауз."""
    rig = make()
    rig.lead_wait = 0
    rig.breaks(what)
    rig.spin()
    rig.mends(what)
    rig.mark()
    rig.spin()
    assert rig.waits() == [POLL_S]
    assert rig.count("lead.wait_s") == 0 and rig.count("voters.wait_s") == 0, "после сбоя срок у соседей не берётся"
    rig.mark()
    rig.spin()
    assert rig.waits() == [0], "после удачного оборота срок снова у машины"


def test_failed_wait_makes_the_same_turn_wait_the_whole_step():
    """Цена ошибки: без срока машины оборот ждёт ноль секунд."""
    rig = make()
    rig.lead_wait = 0
    rig.breaks("voters.wait_s")
    rig.spin()
    assert rig.waits() == [POLL_S]


@pytest.mark.parametrize("what, step", STEPS)
def test_failed_step_is_told_once_per_episode(caplog, what, step):
    """Цена ошибки: сбой, который длится час, пишет строку журнала каждую секунду."""
    rig = make()
    rig.breaks(what)
    for _ in range(6):
        rig.spin()
    assert [line[1] for line in lines(caplog, "sock_turn")] == [step]
    rig.mends(what)
    rig.spin()
    rig.spin()
    rig.breaks(what)
    rig.spin()
    rig.spin()
    assert [line[1] for line in lines(caplog, "sock_turn")] == [step, step]


def test_each_failed_step_has_its_own_episode(caplog):
    """Цена ошибки: сбой одного шага прячет за собой сбой другого."""
    rig = make()
    rig.breaks("voters.turn")
    rig.spin()
    rig.breaks("lead.due")
    rig.spin()
    rig.spin()
    assert [line[1] for line in lines(caplog, "sock_turn")] == ["voter", "due"]


@pytest.mark.parametrize("what, step", STEPS)
def test_next_probe_is_served_after_a_failed_step(what, step):
    """Цена ошибки: один сбой оставляет ответчик немым."""
    rig = make()
    rig.breaks(what)
    rig.spin()
    rig.mends(what)
    p = rig.probe("a1", 3)
    rig.spin()
    assert rig.args("lead.probe_in") == [{"p": p}]
    assert rig.sent() == [(reply_to(p).encode(), (node_addr("a", "a1"), SRC_PORT))]


# ── сторона кандидата в обороте ──────────────────────────────────────────────
class _Cand:
    """Подставная сторона кандидата: срок, отказ оборота, вызовы — в общий журнал стенда."""

    def __init__(self, rig, wait=None):
        self.rig, self.wait, self.fail = rig, wait, None

    def wait_s(self):
        self.rig.log.append(("cand.wait_s", {}))
        return self.wait

    def due(self):
        self.rig.log.append(("cand.due", {}))
        if self.fail is not None:
            raise self.fail


@pytest.mark.parametrize("lead_wait, cand_wait, want", [
    (0.7, 0.2, 0.2),
    (0.2, 0.7, 0.2),
    (None, 0.3, 0.3),
    (0.7, None, 0.7),
    (None, None, POLL_S),
    (None, 5, POLL_S),
    (None, -1, 0),
])
def test_the_term_of_the_candidate_shortens_the_wait(lead_wait, cand_wait, want):
    """Цена ошибки: круг опроса и срок подтверждения машины кандидата ждут шага оборота — решение опаздывает."""
    rig = make(voters=False)
    rig.lead_wait = lead_wait
    rig.sockets.cand_by(_Cand(rig, cand_wait))
    rig.spin()
    assert rig.waits() == [want]


def test_the_candidate_turns_last_in_every_turn():
    """Цена ошибки: сторона кандидата сверяется до своих голосующих — смена своего взгляда доходит до машины
    оборотом позже."""
    rig = make()
    rig.sockets.cand_by(_Cand(rig))
    rig.spin()
    rig.spin()
    body = rig.names("dgram.recv", "voters.turn", "lead.due", "cand.due")
    assert body == ["dgram.recv", "voters.turn", "lead.due", "cand.due"] * 2


def test_a_failed_candidate_turn_is_told_once_and_the_next_turn_waits_the_whole_step(caplog):
    rig = make()
    cand = _Cand(rig, 0)
    cand.fail = RuntimeError("DUMMY")
    rig.sockets.cand_by(cand)
    for _ in range(3):
        rig.spin()
    assert [line[1:] for line in lines(caplog, "sock_turn")] == [("cand", "RuntimeError")]
    assert rig.count("lead.due") == 3, "сбой стороны кандидата отменил срок лидера"
    assert rig.waits() == [0, POLL_S, POLL_S], "после сбойного оборота срок у соседей берётся"
    cand.fail = None
    rig.spin()
    rig.mark()
    rig.spin()
    assert rig.count("cand.wait_s") == 1 and rig.count("cand.due") == 1


def test_the_candidate_taken_off_is_not_called():
    rig = make()
    rig.sockets.cand_by(_Cand(rig, 0))
    rig.sockets.cand_by(None)
    rig.lead_wait = 0.4
    rig.spin()
    assert rig.waits() == [0.4] and rig.count("cand.wait_s") == 0 and rig.count("cand.due") == 0
