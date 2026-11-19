"""Точка расхождения и причины ограждения при смене роли; строка эпохи свежей базы.

Цена ошибки: уход в следование без названной точки, отдавший свои неподтверждённые решения в отправку или
потерявший их номера, — правки администратора перед переездом пропадают молча или затираются событиями держателя
под теми же номерами; возврат права записи, вернувший такой хвост «сразу после точки», — основа применяет его
поверх своих событий с теми же номерами; передача права себе, снявшая ограждение, — запись открывается, пока
кворум ещё против; ограждение, пережившее уход права второй стороне, — после возврата база не пишет решений без
причины; переставленная точка у держателя — следование начинается не с того номера; захват свежей базы, который
нельзя включить до первой смены роли, — первые решения после сопряжения не уходят событиями.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.errors import WriteHeld
from awgbot.agent.reserve.journal.store.model import TailClash

from ._make import Jst, following, holding


def _decide(j: Jst, *names: str) -> None:
    for name in names:
        j.write("INSERT INTO toy_dec (name) VALUES (?)", (name,))


# ── pass_ без названной точки при своих неподтверждённых событиях ────────────

def test_pass_without_a_fork_keeps_the_point_at_the_last_number_and_holds_own_events_under_it(guest):
    """Точка — последний выданный номер; свои неподтверждённые — в отложенный хвост под теми же номерами, то есть
    не после точки: вернуть их возвратом права записи нельзя, пока точку не назовут."""
    holding(guest)
    _decide(guest, "a", "b")
    last = guest.store.last_i()
    with guest.tx() as cur:
        m = guest.store.pass_(cur, holder="peer", role="following", why="moved")
    assert m is not None and (m.fork, m.applied, m.acked) == (last, last, 0), m
    assert guest.events() == (), "свои неподтверждённые остались в журнале к отправке"
    assert guest.store.last_i() == last, "уход в следование потерял выданные номера"
    before = guest.meta()
    with pytest.raises(TailClash) as e:
        with guest.tx() as cur:
            guest.store.rearm(cur, why="button")
    assert e.value.why == "not_after_fork", "отложенный хвост читается «сразу после точки»"
    assert guest.meta() == before


def test_pass_with_the_fork_before_own_events_lets_rearm_bring_them_back(guest):
    """Та же уступка с точкой до своих событий: хвост — сразу после точки, возврат права записи его возвращает."""
    holding(guest)
    _decide(guest, "a", "b")
    nums = [ev.i for ev in guest.events()]
    with guest.tx() as cur:
        guest.store.pass_(cur, holder="peer", role="following", why="moved", fork=0)
    with guest.tx() as cur:
        guest.store.rearm(cur, why="button")
    assert [ev.i for ev in guest.events()] == nums


# ── repoint только в следовании ──────────────────────────────────────────────

def test_repoint_while_holding_is_false_and_changes_nothing(main):
    holding(main)
    before = main.meta()
    with main.tx() as cur:
        assert main.store.repoint(cur, 7, why="fresh_st") is False
    assert main.meta() == before


# ── причины ограждения и передача права ──────────────────────────────────────

def test_passing_to_self_while_fenced_is_already_so_and_stays_fenced(main):
    holding(main)
    with main.tx() as cur:
        main.store.fence(cur, "quorum")
    before = main.meta()
    with main.tx() as cur:
        assert main.store.pass_(cur, holder="self", role="holder", why="home") is None
    assert main.meta() == before and before.role == "fenced"


def test_the_fence_reasons_survive_a_pass_to_self_with_a_larger_epoch(main):
    holding(main)
    with main.tx() as cur:
        main.store.fence(cur, "quorum")
    e = main.meta().epoch
    with main.tx() as cur:
        m = main.store.pass_(cur, holder="self", role="holder", why="home", epoch=e + 5)
    assert m is not None and (m.epoch, m.role, m.fence) == (e + 5, "fenced", ("quorum",)), m


@pytest.mark.parametrize("how", ["pass_", "adopt", "hand_over"])
def test_the_right_leaving_to_the_peer_clears_the_fence_reasons(main, how):
    holding(main)
    with main.tx() as cur:
        main.store.fence(cur, "quorum")
    e = main.meta().epoch
    with main.tx() as cur:
        if how == "pass_":
            main.store.pass_(cur, holder="peer", role="following", why="x")
        elif how == "adopt":
            main.store.adopt(cur, e + 1, why="x")
        else:
            main.store.hand_over(cur, why="x")
    m = main.meta()
    assert (m.holder, m.role, m.fence) == ("peer", "following", ()), m
    with main.tx() as cur:
        back = main.store.pass_(cur, holder="self", role="holder", why="home")
    assert back is not None and (back.role, back.fence) == ("holder", ()), "после возврата права — без причины"


# ── строка эпохи свежей базы ─────────────────────────────────────────────────

def test_a_fresh_base_is_epoch_zero_holder_here_without_capture(main):
    m = main.meta()
    assert (m.epoch, m.holder, m.role, m.fence, m.capture, m.applied, m.acked, m.fork) == (
        0, "self", "holder", (), False, 0, 0, 0), m


def test_capture_on_a_fresh_base_turns_on_at_once(main):
    """Строки эпохи ещё нет — включение захвата заводит её с прежними значениями и сразу пишет события."""
    assert main.store.capture_put(True) is True
    m = main.meta()
    assert (m.epoch, m.holder, m.role, m.capture) == (0, "self", "holder", True), m
    _decide(main, "a")
    assert [ev.t for ev in main.events()] == ["toy_dec"], "решение после включения захвата не стало событием"


def test_a_follower_refuses_decisions_with_the_capture_off(main):
    """Запрет от захвата не зависит: следующий без журнала тоже не пишет решений."""
    following(main)
    main.store.capture_put(False)
    with pytest.raises(WriteHeld):
        main.write("INSERT INTO toy_dec (name) VALUES ('x')")
