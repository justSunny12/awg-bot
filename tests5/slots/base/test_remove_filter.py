"""Файервол после снятия слота: таблицу без снятого линка ставит такт файервола по коммиту «данные» слотов, который
идёт после шага линка; прямого вызова порта `Filter.refresh` нет ни для первого слота, ни для прочих.

Цена ошибки: без коммита «данные» после шага линка порт снятого линка открыт до следующего периода такта; лишний
прямой вызов — второй ход сверки на одно действие.
"""
from __future__ import annotations

import pytest

from .._fwtrail import data_after, last_link, refreshes, watch


@pytest.mark.parametrize("slot", [1, 2])
def test_removing_a_slot_leaves_the_firewall_to_its_tick_after_a_data_commit(w, slot):
    w.usable_slot(1, w.admin_device("Pi1"))
    w.usable_slot(2, w.admin_device("Pi2"))
    watch(w)
    w.trail.clear()
    with w.admin_acts():
        w.slots.remove(slot)
    assert data_after(w, last_link(w)), "после шага линка снятого слота нет коммита «данные» слотов"
    assert refreshes(w) == 0, "после снятия слота файервол сверен прямым вызовом, а не тактом"
