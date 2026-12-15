"""Сопряжение заводит строку слота без признака «предпочтительный»: признака нет ни у первого слота, ни у
следующих, и столбца для него в таблице нет.

Цена ошибки: сопряжение пишет столбец, которого в схеме нет, — первый же шлюз не встаёт.
"""
from __future__ import annotations

from ._make import Session, code_for, first_of


def _join(w) -> int:
    j = w.issue().join
    gw = w.gws[j.slot]
    s = Session(w, gw, j.slot)
    eph = first_of(s.send(gw.join_hello(j.id)), "join_eph")
    with w.acts():
        w.slots.join_code(j.slot, j.id, code_for(gw, eph, j.id))
    return int(j.slot)


def test_the_first_and_the_second_slot_join_alike(w):
    a = _join(w)
    b = _join(w)
    assert [int(s.id) for s in w.slots.list()] == sorted([a, b])
    assert not any(hasattr(s, "preferred") for s in w.slots.list())
