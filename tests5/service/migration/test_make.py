"""Самопроверка стенда migration (`_make.py`): подставные `peers`, `traffic`, место порта `devices.Relocation`,
служба хоста.

Цена ошибки: подставной `peers` показывает окно переезда до `iface_define` или не меняет роли при повышении —
тесты подготовки и финала проверяют стенд, а не модуль; рукопожатия отдаются не по договору `traffic`; окно
переезда открыто до сборки модуля — устройства стенда рождаются парой сами.
"""
from __future__ import annotations

import pytest

from awgbot.core.host import api as host_api
from awgbot.core.unit import api as unit_api
from awgbot.proto.errors import ApiError
from tests5.people.devices._make import Wires

from ._make import MAIN, NEXT, Peers, Relocation, Traffic, host_fake, resolver_fake, slots_fake


def test_the_window_interface_appears_after_define_and_swaps_on_promote():
    p = Peers(Wires())
    assert [(i.name, i.role) for i in p.api.ifaces()] == [(MAIN, "main")]
    got = p.api.iface_define(NEXT, "198.51.100", None)
    assert (got.iface.name, got.iface.role, got.created) == (NEXT, "moving", True)
    assert [(i.name, i.role) for i in p.api.ifaces()] == [(MAIN, "main"), (NEXT, "moving")]
    assert [lane.name for lane in p.wires.lanes] == [MAIN, NEXT], "конфиг пиров не видит второй дорожки"
    p.api.iface_promote(NEXT)
    assert [(i.name, i.role) for i in p.api.ifaces()] == [(NEXT, "main")]
    assert [(i.name, i.role) for i in p.api.former()] == [(MAIN, "old")]


def test_promote_of_a_non_window_and_retire_of_the_main_are_refused_like_peers():
    p = Peers(Wires())
    with pytest.raises(ApiError) as e:
        p.api.iface_promote(NEXT)
    assert e.value.data["why"] == "no_iface"
    with pytest.raises(ApiError) as e:
        p.api.iface_retire(MAIN)
    assert e.value.data["why"] == "main"
    p.api.iface_define(NEXT, "198.51.100", None)
    assert p.api.iface_retire(NEXT) is True and p.window is None


def test_handshakes_answer_each_asked_record():
    t = Traffic()
    t.online(7)
    got = t.api.handshakes([7, 8])
    assert [(h.device, h.at is not None) for h in got] == [(7, True), (8, False)]


def test_the_relocation_place_is_closed_until_the_module_is_built():
    r = Relocation()
    assert r.port.state().open is False


def test_the_host_service_answers_by_the_core_contract():
    h = host_fake(applied=1, target=2)
    gen = h.of("host", host_api.Api).awg_gen()
    assert (gen.applied, gen.target) == (1, 2)
    assert h.of("host", host_api.Api).awg_prune().end == "ok"
    h.of("unit", unit_api.Api).restart("awg-agent.service")
    assert h.ops() == ["host.awg_gen", "host.awg_prune", "unit.restart"]


def test_the_resolver_and_slots_answer_by_default():
    r, s = resolver_fake(), slots_fake()
    assert r.moving_start(NEXT) == "198.51.100.1" and r.moving_promote(MAIN) == "198.51.100.1"
    assert s.by_device(1) is None and s.old_uplink() == []
