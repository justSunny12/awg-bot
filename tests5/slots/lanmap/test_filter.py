"""Файервол после VPN-транзита: форвардинг линк ↔ линк между слотами с транзитом ставит такт файервола по коммиту
«данные» слотов; прямого вызова порта `Filter.refresh` нет.

Цена ошибки: без коммита «данные» транзит включён, а форвардинг между линками закрыт до следующего периода такта;
лишний прямой вызов — второй ход сверки на одно действие.
"""
from __future__ import annotations

import pytest

from .._fwtrail import data_after, refreshes, watch


@pytest.mark.parametrize("on", [True, False])
def test_switching_the_transit_leaves_the_firewall_to_its_tick_after_a_data_commit(w, on):
    w.usable_slot(1, lan=["192.168.1.0/24"], lan_mode=not on)
    w.usable_slot(2, lan=["192.168.2.0/24"], lan_mode=True)
    watch(w)
    w.trail.clear()
    with w.admin_acts():
        w.slots.lan_mode(1, on)
    assert data_after(w), "переключение транзита — не коммит «данные» слотов: такт файервола не проснётся"
    assert refreshes(w) == 0, "после переключения транзита файервол сверен прямым вызовом, а не тактом"
