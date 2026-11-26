"""Слово `state` гостевого канала при живом решении кандидата: пока приём не открыт, а решение «забираю» живо, шлюзу
основы говорится `taking`, а не `idle` — по `idle` он откатил бы эпоху, поднятую `qtake`."""
from __future__ import annotations

from dataclasses import replace
from typing import Iterator

import pytest

from awgbot.agent.reserve.fsm.views import Taking

from ._make import Rig, build_guest, make
from .test_guest_link import _enter, _states

TAKING = Taking(e=3, nodes=("a1",), stage="confirm", paused=False, busy=0)


@pytest.fixture
def rig(tmp_path) -> Iterator[Rig]:
    r = make(tmp_path)
    r.guest = build_guest(r)
    yield r
    r.halt()


def decide(r, taking=TAKING) -> None:
    r.cand_view = replace(r.cand_view, taking=taking)


@pytest.mark.parametrize("state", ["idle", "relaying"])
def test_the_first_word_of_a_session_amid_a_decision_is_taking(rig, state):
    """Цена ошибки: шлюз, переподключившийся посреди решения, слышит `idle` и снимает эпоху, на которой стоит его
    подтверждение."""
    rig.run_guest()
    rig.in_view = replace(rig.in_view, state=state)
    decide(rig)
    _, _, first = _enter(rig)
    assert first.word.state == "taking"


def test_the_decision_gone_is_idle_said_on_the_change(rig):
    """Цена ошибки: решение снято, а шлюзы основы держат поднятую эпоху до переподключения."""
    rig.run_guest()
    decide(rig)
    peer, gw, _ = _enter(rig)
    rig.live_tick(5)
    _states(rig, peer, gw)
    rig.cand_view = replace(rig.cand_view, taking=None)
    rig.live_tick(5)
    assert [g.word.state for g in _states(rig, peer, gw)] == ["idle"]
    rig.live_tick(5)
    assert _states(rig, peer, gw) == [], "слово повторилось без смены"


def test_an_open_reception_amid_a_decision_is_serving(rig):
    """Цена ошибки: приём уже открыт, а шлюзу говорят «решение идёт» — он не считает пользователей принятыми."""
    rig.run_guest()
    rig.in_view = replace(rig.in_view, state="serving", move=2)
    decide(rig, replace(TAKING, stage="opened"))
    _, _, first = _enter(rig)
    assert first.word.state == "serving"


def test_an_unreadable_candidate_projection_says_nothing_this_tick(rig):
    """Цена ошибки: «не узнать» читается как «решения нет» — шлюзу уходит `idle` посреди решения."""
    rig.run_guest()
    peer, gw, _ = _enter(rig)
    rig.live_tick(5)
    _states(rig, peer, gw)
    known = rig.cand_view
    rig.cand_view = None
    rig.guest.state_changed()
    rig.live_tick(5)
    assert _states(rig, peer, gw) == [], "проекция кандидата не прочиталась: слово в этот такт не говорится"
    rig.cand_view = replace(known, taking=TAKING)
    rig.live_tick(5)
    assert [g.word.state for g in _states(rig, peer, gw)] == ["taking"]
