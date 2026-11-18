"""Самопроверка обвязки devices (`_make.py`): подставной конфиг пиров, окно переезда, журнал портов.

Цена ошибки: подставной конфиг «занимает» не те адреса или теряет снятый пир — тесты выдачи адреса и
снятия зелёные по ошибке обвязки; журнал исполнений путает порядок слоёв.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused

from ..users._make import PSK, key
from ._make import MAIN, NEXT, Window, Wires, lifecycle_journal


def test_wires_put_occupy_and_drop_like_a_config():
    w = Wires()
    assert [x.name for x in w.port.lanes()] == [MAIN] and w.port.psk(MAIN) == PSK
    assert w.port.put(MAIN, key(1), PSK, "192.0.2.2") is True
    assert w.port.put(MAIN, key(1), PSK, "192.0.2.2") is False, "тот же пир поставлен второй раз"
    w.foreign(key(2), "192.0.2.9")
    assert w.port.occupied(MAIN) == ["192.0.2.2", "192.0.2.9"] and w.port.occupied(NEXT) == []
    assert w.port.drop(MAIN, key(1)) is True and w.port.drop(MAIN, key(1)) is False
    assert w.addresses() == {"192.0.2.9"}


def test_wires_refuse_until_healed_and_the_window_adds_a_lane():
    w = Wires()
    err = w.refuse("put")
    with pytest.raises(HostRefused) as e:
        w.port.put(MAIN, key(1), PSK, "192.0.2.2")
    assert e.value is err and w.peers[MAIN] == {}
    w.heal("put")
    assert w.port.put(MAIN, key(1), PSK, "192.0.2.2") is True
    w.window()
    assert [x.name for x in w.port.lanes()] == [MAIN, NEXT]


def test_the_window_state_and_its_twin_call():
    win = Window()
    assert win.port.state().open is False
    win.open()
    assert win.port.state().open is True
    win.restart_pending()
    assert win.port.state().restart_pending is True

    class Devices:
        def twin_add(self, device, iface):
            return (device, iface)

    win.devices = Devices()
    assert win.port.twin(7) == (7, NEXT)


def test_the_lifecycle_journal_keeps_order_across_fakes():
    j, fakes = lifecycle_journal()
    fakes[2].device_born(5, 1)
    fakes[0].device_leaving(5, True)
    fakes[1].device_moved(5, 1, "moved")
    assert j.calls == [("routing.Lifecycle", "device_born", (5, 1)), ("blocks.Lifecycle", "device_leaving", (5, True)),
                       ("traffic.Lifecycle", "device_moved", (5, 1, "moved"))]
    assert j.of("device_leaving") == [("blocks.Lifecycle", (5, True))]
