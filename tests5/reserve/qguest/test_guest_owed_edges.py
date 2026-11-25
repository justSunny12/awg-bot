"""Лидер кворума гостевого экземпляра: края должного шага — каким шагом идёт повтор, обратный шаг машины, событие,
прошедшее мимо правила, выключенный кворум линии.

Цена ошибки: возврат, которого правило не даёт (адрес приёма у основы), держит нулевой срок без конца; обратный шаг
машины уходит автомату шагом, которого строка не ждёт; машина, созданная заново, несёт долг прежней.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from ._make import FENCED, KEY, T, TL, UNFENCED, make


def _steps(rig):
    """Шаги событий такта машины лидера, которые сторона слала автомату, по порядку."""
    return [e.body.step for m, e in rig.sent if m == KEY and e.kind == TL]


def _owed_fence(tmp_path):
    rig = make(tmp_path, epoch=0).lead()
    rig.shift(T.yes_window_s)
    rig.side.due()
    rig.shift(T.down_s)
    rig.role_fail = True
    with pytest.raises(RuntimeError):
        rig.side.due()
    assert rig.side.wait_s() == 0 and _steps(rig)[-1] == "fence"
    return rig


def _owed_unfence(tmp_path):
    rig = make(tmp_path, epoch=0).lead().lose()
    for _ in range(3):
        rig.see("a", "a1")
        rig.side.due()
        rig.shift(10)
    rig.see("a", "a1")
    rig.role_fail = True
    with pytest.raises(RuntimeError):
        rig.side.due()
    assert rig.state() == "fenced" and rig.side.wait_s() == 0 and _steps(rig)[-1] == "unfence"
    return rig


def test_an_event_that_passed_without_its_rule_drops_an_owed_unfence(tmp_path):
    """Адрес приёма ушёл к основе: правило возврата гостю права записи не даёт, а ограждение в строке стоит.
    Цена ошибки: долг переживает прошедшее событие, срок остаётся нулевым, и оборот шлёт событие без конца."""
    rig = _owed_unfence(tmp_path)
    rig.guest_in = replace(rig.guest_in, hook_foreign=True)
    rig.role_fail = False
    rig.side.due()
    assert rig.state() == "fenced" and rig.data().fenced is not None and rig.told(UNFENCED) == []
    assert rig.side.wait_s() != 0, "событие прошло — долга нет, какая бы строка ни сработала"
    sent = len(_steps(rig))
    rig.side.due()
    assert len(_steps(rig)) == sent
    assert rig.see("a")[0].r == "fenced", "машину ограждает сверка: журнал записи не даёт"


def test_the_reverse_step_of_an_owed_fence_goes_as_hold(tmp_path):
    """Кворум вернулся и продержался срок возврата: строка лишения не видела. Цена ошибки: автомату уходит шаг
    возврата, которого строка без ограждения не ждёт."""
    rig = _owed_fence(tmp_path)
    for _ in range(3):
        rig.see("a", "a1")
        with pytest.raises(RuntimeError):
            rig.side.due()
        assert _steps(rig)[-1] == "fence"
        rig.shift(10)
    rig.see("a", "a1")
    rig.side.due()                               # событие без записи роли проходит и при отказе писателя
    assert _steps(rig)[-1] == "hold"
    assert rig.side.wait_s() == T.yes_window_s and rig.see("a")[0].r == "lead"
    assert rig.told(FENCED) == [] and "T28" not in rig.rules()


def test_the_reverse_step_of_an_owed_unfence_goes_as_hold(tmp_path):
    """Кворум пропал на срок лишения: строка так и огорожена. Цена ошибки: автомату уходит шаг лишения поверх
    стоящего ограждения."""
    rig = _owed_unfence(tmp_path)
    rig.shift(T.yes_window_s)
    with pytest.raises(RuntimeError):
        rig.side.due()
    assert _steps(rig)[-1] == "unfence" and rig.side.wait_s() == 0
    rig.shift(T.down_s)
    rig.side.due()
    assert _steps(rig)[-1] == "hold"
    assert rig.state() == "fenced" and rig.side.wait_s() is None
    assert rig.told(UNFENCED) == [] and len(rig.told(FENCED)) == 1


def test_an_owed_start_fence_is_repeated_by_the_hold_step(tmp_path):
    """Ограждение старта — не шаг лишения: правило читает признаки тела. Цена ошибки: повтор идёт шагом `fence`, и
    при ином порядке строк таблицы новая машина говорит «без кворума»."""
    rig = make(tmp_path).lead()
    rig.word(None)
    rig.word()
    before = len(_steps(rig))
    rig.send_fail.add(TL)
    rig.side.tick()
    with pytest.raises(RuntimeError):
        rig.side.due()
    rig.send_fail.clear()
    rig.side.due()
    assert rig.rules()[-1] == "T26" and rig.told(FENCED) == []
    assert _steps(rig)[before:] == ["hold"] * 3


def test_a_line_quorum_switched_off_drops_an_owed_fence(tmp_path):
    """Хозяин сказал: кворум линии выключен — машина снята. Цена ошибки: машина, созданная заново, несёт долг
    прежней — нулевой срок и шаг лишения первым событием."""
    rig = _owed_fence(tmp_path)
    rig.role_fail = False
    rig.word(active=False)
    assert rig.side.wait_s() is None
    rig.side.tick()
    assert "T28" not in rig.rules() and rig.told(FENCED) == []
    rig.word()
    assert rig.side.wait_s() is None, "у новой машины без проб срока нет"
    rig.side.tick()
    assert _steps(rig)[-1] == "hold" and "T28" not in rig.rules()


def test_a_line_changed_by_one_word_makes_the_machine_anew_and_owes_nothing(tmp_path):
    """Сторона сменилась одним словом, без снятия машины. Цена ошибки: машина другой линии несёт долг прежней."""
    rig = _owed_fence(tmp_path)
    rig.role_fail = False
    rig.word("b", members=("b", "a", "b1", "b2"))
    assert rig.side.wait_s() is None
    rig.side.tick()
    assert "fence" not in _steps(rig)[-1:] and "T28" not in rig.rules()
