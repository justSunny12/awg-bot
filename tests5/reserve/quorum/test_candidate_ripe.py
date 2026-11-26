"""Чтение `Candidate.ripe_at`: когда машина выдаст первый `Confirm`, если голоса удержатся; случаи «решения не будет»;
чтение шагов не даёт."""
from __future__ import annotations

import pytest

from awgbot.agent.quorum import api
from awgbot.agent.quorum import model as qm
from tests5.reserve.quorum import _make as M
from tests5.reserve.quorum._make import T, T0

UP, HOLD = T.up_s, T.hold_s


def _uns(v=3):
    return {n: "uns" for n in M.voters(v)[1:]}


def _confirms(ev):
    return [t for t, s in ev if isinstance(s, qm.Confirm)]


def _voting(made=0.0):
    """Своё «нет» и «нет» шлюзов стоят с T0; решение ещё не созрело."""
    c = M.candidate(3, now=made)
    c.set_own("uns", T0)
    assert _confirms(M.run(c, T0, T0 + 5, _uns())) == []
    return c


@pytest.mark.parametrize("made, want", [(0.0, T0 + UP), (T0 - 5, max(T0 + UP, T0 - 5 + HOLD))])
def test_ripe_at_is_the_moment_of_the_first_confirm(made, want):
    """Цена ошибки: карточка обещает «забираю» в срок, в который машина подтверждать не начнёт."""
    c = _voting(made)
    at = c.ripe_at(T0 + 5)
    assert at == want
    assert _confirms(M.run(c, T0 + 5, T0 + 500, _uns()))[0] == at


def test_none_while_a_decision_runs():
    c = _voting()
    M.run(c, T0 + 5, T0 + UP, _uns())
    assert c.confirming() and c.ripe_at(T0 + UP) is None


def test_none_while_the_machine_waits_for_the_round_after_a_dropped_decision():
    c = _voting()
    M.run(c, T0 + 5, T0 + UP, _uns())
    c.drop(T0 + UP + 1)
    assert not c.confirming() and c.ripe_at(T0 + UP + 1) is None


def test_none_without_members():
    c = api.candidate("a", "b", T, M.one, 0.0)
    c.set_own("uns", T0)
    assert c.ripe_at(T0 + 1000) is None


def test_none_when_the_own_vote_alone_would_be_the_majority():
    c = M.candidate(1)
    c.set_own("uns", T0)
    assert c.ripe_at(T0 + 1000) is None


def test_reading_gives_no_steps_and_changes_nothing():
    """Цена ошибки: экран, читающий срок, сдвигает круги опроса — решение зависит от того, смотрят ли на карточку."""
    read, plain = _voting(), _voting()
    assert read.ripe_at(T0 + 5) == read.ripe_at(T0 + 5)
    assert M.run(read, T0 + 5, T0 + 300, _uns()) == M.run(plain, T0 + 5, T0 + 300, _uns())
