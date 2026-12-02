"""Верный код нового слота — номер меняет хозяина: история номера у маршрутизации уходит той же транзакцией, до
строки слота; замена устройства в слоте номер не меняет.

Цена ошибки: новый шлюз под номером снятого начинает с серии, окна и удержания прежнего — трафик ложится на него
без его собственных замеров; замена устройства стирает историю живого слота.
"""
from __future__ import annotations

import pytest

from ._make import accepted, tx_open


def test_the_code_of_a_new_slot_clears_the_routing_history_of_its_number_before_the_row(w):
    seen: list[tuple[int, list[int], bool]] = []
    w.up.set("traffic.forget", lambda slot: seen.append((int(slot), [s.id for s in w.slots.list()], tx_open(w))))
    accepted(w)
    assert seen == [(1, [], True)], "история номера не стёрта до строки нового слота в её транзакции"
    assert [s.id for s in w.slots.list()] == [1]


@pytest.mark.parametrize("kind", ["replace", "same"])
def test_the_code_of_a_join_into_its_own_slot_keeps_the_routing_history(w, kind):
    w.slot(1, lan=["192.168.1.0/24"], lan_mode=True)
    w.trail.clear()
    accepted(w, kind=kind, slot=1)
    assert w.trail.of("traffic.forget") == []
