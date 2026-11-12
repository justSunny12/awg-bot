"""Ограждение кворума при второй стороне без новой формы канала пары: снять его больше
некому (машины лидера с ней нет), и оно снимается само — но не раньше, чем вторая сторона в
этом процессе сама сказала, что моих пользователей не несёт.

Мир — лидер «Alpha» с машиной лидера и пробами голосующих (tests/integration/
test_reserve_quorum_fence.py); вторая сторона говорит словом `st` прежнего выпуска.

Цена ошибки: сервер поднят на новом выпуске после аварии, а его пользователи уже у сервера
4.2.0 (тот забрал их по кворуму, пока этот лежал) — снятое до её слова ограждение даёт второго
писателя: правки здесь при живом госте там; ограждение, не снятое после её «не несу», — бот
этого сервера без решений до обновления второго; снятое в ходе переезда — решения посреди
передачи пользователей.
"""
from __future__ import annotations

import pytest

from awgbot.common import pairid1
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration import test_reserve_quorum_fence as fq

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
q = fq.q

PRIOR = list(pairid1.CAPS_PRIOR) + list(pairid1.JOURNAL_CAPS_PRIOR)


def _fenced_then_prior(q, **st) -> None:
    """Лидер лишился кворума; вторая сторона заговорила словом прежнего выпуска."""
    fq._lead(q)
    fq._fence(q)
    assert q.s.reserve_quorum_fenced(), "подготовка: лидер не лишён кворума"
    rm.st_in(q.s, version="4.2.0", caps=PRIOR, **st)
    assert q.s.reserve_peer_below_floor(), "подготовка: вторая сторона не считается стороной без новой формы"


def test_her_word_that_she_carries_none_of_mine_lifts_the_fence(q):
    _fenced_then_prior(q, **{"in": "idle"})
    q.s.quorum_tick()
    assert not q.s.reserve_quorum_fenced() and q.meta()[:2] == ("self", "holder")


def test_after_a_restart_the_fence_holds_until_her_first_word(q):
    _fenced_then_prior(q, **{"in": "idle"})
    q.s.reserve_session_reset()                           # перезапуск: её прежнее слово — из прошлого процесса
    q.s.quorum_tick()
    assert q.s.reserve_quorum_fenced() and q.meta()[:2] == ("self", "follower"), "ограждение снято до её слова"
    rm.st_in(q.s, version="4.2.0", caps=PRIOR, **{"in": "idle"})
    q.s.quorum_tick()
    assert not q.s.reserve_quorum_fenced() and q.meta()[:2] == ("self", "holder")


@pytest.mark.parametrize("inn", ["taking", "serving", "releasing"])
def test_while_she_carries_my_users_the_fence_holds(q, inn):
    _fenced_then_prior(q, **{"in": inn})
    for _ in range(3):
        q.s.quorum_tick()
    assert q.s.reserve_quorum_fenced() and q.meta()[:2] == ("self", "follower")
    rm.st_in(q.s, version="4.2.0", caps=PRIOR, **{"in": "idle"})   # вернула
    q.s.quorum_tick()
    assert not q.s.reserve_quorum_fenced()


def test_after_the_link_was_lost_the_fence_holds_until_a_fresh_word(q):
    _fenced_then_prior(q, **{"in": "idle"})
    q.s.rsv_update("rsv_peer_state", st_stale=True)       # связь терялась: её слово — до потери
    q.s.quorum_tick()
    assert q.s.reserve_quorum_fenced()


@pytest.mark.parametrize("out", ["leaving", "away", "returning"])
def test_during_a_move_the_structural_lift_waits(q, out):
    _fenced_then_prior(q, **{"in": "idle"})
    q.s.rsv_update("rsv_out", state=out)
    q.s.quorum_tick()
    assert q.s.reserve_quorum_fenced(), f"ограждение снято в ходе переезда ({out})"
