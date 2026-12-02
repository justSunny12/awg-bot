"""Верный код нового слота — номер меняет хозяина: история номера у маршрутизации уходит той же транзакцией, до
строки слота; замена устройства в слоте номер не меняет.

Цена ошибки: новый шлюз под номером снятого начинает с серии, окна и удержания прежнего — трафик ложится на него
без его собственных замеров; замена устройства стирает историю живого слота.
"""
from __future__ import annotations

from ._make import Session, code_for, first_of


def _accepted(w, **kw):
    j = w.issue(**kw).join
    gw = w.gws[j.slot]
    s = Session(w, gw, j.slot)
    eph = first_of(s.send(gw.join_hello(j.id)), "join_eph")
    with w.acts():
        w.slots.join_code(j.slot, j.id, code_for(gw, eph, j.id))
    return j


def test_the_code_of_a_new_slot_clears_the_routing_history_of_its_number_before_the_row(w):
    seen: list[tuple[int, list[int]]] = []
    w.up.set("traffic.forget", lambda slot: seen.append((int(slot), [s.id for s in w.slots.list()])))
    _accepted(w)
    assert seen == [(1, [])], "история номера не стёрта до строки нового слота"
    assert [s.id for s in w.slots.list()] == [1]


def test_the_code_of_a_replace_join_keeps_the_routing_history(w):
    w.slot(1, lan=["192.168.1.0/24"], lan_mode=True)
    w.trail.clear()
    _accepted(w, kind="replace", slot=1)
    assert w.trail.of("traffic.forget") == []
