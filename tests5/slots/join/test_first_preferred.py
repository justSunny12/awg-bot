"""Первый слот вовсе — предпочтительный сам (как 4.2.0): при равном выборе (холодный старт) трафик идёт на него.
Следующие слоты признака не получают; ушёл первый — признак не переходит на оставшиеся.

Цена ошибки: у установки с двумя шлюзами после перезагрузки хоста трафик остаётся на случайном несущем вместо
первого шлюза; второй шлюз отбирает признак у первого; новый шлюз при оставшихся становится предпочтительным.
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


def _marks(w) -> dict[int, bool]:
    return {int(s.id): s.preferred for s in w.slots.list()}


def test_the_first_slot_is_preferred_and_the_second_is_not(w):
    a = _join(w)
    assert _marks(w) == {a: True}
    b = _join(w)
    assert _marks(w) == {a: True, b: False}


def test_after_the_first_is_removed_a_new_slot_follows_no_rows_yet(w):
    a = _join(w)
    b = _join(w)
    with w.admin_acts():
        w.slots.remove(a)
    c = _join(w)
    assert _marks(w) == {b: False, c: False}, "признак достался слоту при оставшихся"
    with w.admin_acts():
        w.slots.remove(b)
        w.slots.remove(c)
    d = _join(w)
    assert _marks(w) == {d: True}, "слот на пустом месте не стал предпочтительным"
