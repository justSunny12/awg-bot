"""Новая команда слота поверх недоведённой: прежняя заявка принята кодом, а постоянные ключи не встали; отказ на
повторной выдаче; обрыв между фиксацией ключей и концом заявки.

Цена ошибки: вторая команда отменена — слот висит под карантином на ключах истёкшего токена, заявки нет, а
устройство, заведённое первым кодом, осталось в списке; отказ повторной выдачи вернул линк, а прежняя заявка открыта
и собирает «команду» из постоянных ключей шлюза; только что подключённый шлюз снят сроком через час.
"""
from __future__ import annotations

import pytest

from .._make import link_name
from awgbot.agent.slots.join import _accept
from ._make import UNDO_NEW_FIRST, UNDO_REPLACE, Session, accepted, code_for, first_of, link_steps


def _cancel(w, j) -> None:
    with w.acts():
        got = w.slots.join_cancel(j.slot, j.id)
    assert got is not None and got.revert.ok is True


@pytest.mark.parametrize("kind", ["same", "replace"])
def test_a_cancelled_command_over_an_accepted_new_slot_leaves_nothing(w, kind):
    accepted(w)
    made = w.slots.get(1).device
    j = w.issue(kind, 1).join
    w.trail.clear()
    _cancel(w, j)
    assert w.slots.list() == [] and w.slots.joins() == []
    assert made not in {d.id for d in w.devices.all()}, "устройство первого кода осталось без слота"
    assert link_steps(w, link_name(1)) == [UNDO_NEW_FIRST], "линк слота остался на ключах истёкшего токена"
    assert w.slots.join_peek().slot == 1


def test_the_debt_goes_through_a_chain_of_commands(w):
    accepted(w)
    w.issue("same", 1)
    _cancel(w, w.issue("same", 1).join)
    assert w.slots.list() == [], "третья команда забыла, что слот не был подключён"


def test_a_cancelled_command_over_an_accepted_replacement_returns_the_first_device(w):
    d = w.admin_device("Pi1")
    w.slot(1, d)
    accepted(w, kind="replace", slot=1)
    made = w.slots.get(1).device
    assert made != d
    j = w.issue("same", 1).join
    w.trail.clear()
    _cancel(w, j)
    assert w.slots.get(1).device == d, "линк — у прежнего шлюза, а слот — у недоведённого"
    assert UNDO_REPLACE in link_steps(w, link_name(1))
    assert made not in {x.id for x in w.devices.all()}


def test_a_finished_command_over_an_unfinished_one_owes_nothing(w):
    """Вторая команда принята кодом: слот остаётся у её устройства."""
    accepted(w)
    device = w.slots.get(1).device
    accepted(w, kind="same", slot=1)
    assert w.slots.get(1).device == device and w.slots.join(1).state == "accepted"


def test_a_refused_second_issue_closes_the_first_command(w):
    w.slot(1)
    old = w.issue("replace", 1).join
    w.trail.clear()
    w.host_refuse("link.slot_side", "failed", why="read")
    with pytest.raises(Exception):
        w.issue("replace", 1)
    w.host_heal("link.slot_side")
    assert UNDO_REPLACE in link_steps(w, link_name(1))
    assert w.slots.join(1) is None, "линк возвращён, а прежняя заявка открыта"
    assert w.slots.join_command(1, old.id) is None
    assert w.slots.get(1).replacing is False


def test_a_finished_replacement_over_an_unfinished_one_leaves_no_device_of_the_first_code(w):
    """Первый код завёл устройство, ключи не встали; вторая замена доведена — «Шлюз N» первого кода с живым пиром и
    занятым адресом остался бы в списке администратора."""
    d = w.admin_device("Pi1")
    w.slot(1, d)
    accepted(w, kind="replace", slot=1)
    first = w.slots.get(1).device
    accepted(w, kind="replace", slot=1)
    second = w.slots.get(1).device
    assert len({d, first, second}) == 3
    ctx = w.built.api._ctx
    assert _accept.finish(ctx, ctx.parts.join._mem, 1) is True
    left = {x.id for x in w.devices.all()}
    assert first not in left and {d, second} <= left


def test_a_second_issue_that_did_not_begin_keeps_the_code_of_the_first(w):
    """Служба хоста занята — шаг не исполнялся: прежняя команда цела, и код с экрана шлюза принимается."""
    w.slot(1)
    j = w.issue("replace", 1).join
    gw = w.gws[1]
    s = Session(w, gw, 1)
    eph = first_of(s.send(gw.join_hello(j.id)), "join_eph")
    w.host_refuse("link.slot_join", "busy", why="job")
    with pytest.raises(Exception):
        w.issue("replace", 1)
    w.host_heal("link.slot_join")
    with w.acts():
        assert w.slots.join_code(1, j.id, code_for(gw, eph, j.id)).result == "ok"
