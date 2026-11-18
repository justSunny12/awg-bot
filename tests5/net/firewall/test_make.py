"""Самопроверка обвязки стенда firewall: подставная служба хоста таблицы ведёт себя по договору `core.fw`.

Цена ошибки: тест пробы зелёный потому, что подставная служба хоста сама «возвращает принятую» не по сроку
или не кончает пробу при постановке другой таблицы, — и дефект модуля получает печать «проверено».
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.core.fw import api as fw_api
from awgbot.core.fw.model import HostSpec
from tests5.kit import FakeClock

from ._make import Names, Scene, nets, ports_of


def _fw(scene: Scene):
    return scene.host.of("fw", fw_api.Api)


def test_a_trial_returns_the_accepted_table_by_its_term():
    clock = FakeClock()
    scene = Scene(clock)
    fw = _fw(scene)
    fw.host_put(HostSpec(ssh_port=22))
    fw.host_try(HostSpec(ssh_port=22, filter=True), 60)
    assert fw.host_state().try_left == 60
    clock.shift(seconds=61)
    state = fw.host_state()
    assert (state.try_left, state.try_over) == (0, False) and scene.trial is None


def test_a_stuck_trial_is_over_until_the_accepted_table_comes_back():
    clock = FakeClock()
    scene = Scene(clock)
    fw = _fw(scene)
    fw.host_put(HostSpec(ssh_port=22))
    fw.host_try(HostSpec(ssh_port=22, filter=True), 30)
    scene.stuck = True
    clock.shift(seconds=31)
    assert fw.host_state().try_over is True
    scene.stuck = False
    assert fw.host_state().try_over is False


def test_another_table_ends_the_trial_and_the_same_one_leaves_it():
    scene = Scene(FakeClock())
    fw = _fw(scene)
    accepted = HostSpec(ssh_port=22)
    fw.host_put(accepted)
    fw.host_try(HostSpec(ssh_port=22, filter=True), 60)
    assert fw.host_put(accepted).try_ended is False and scene.trial is not None
    got = fw.host_put(HostSpec(ssh_port=22, tunnel_admin4=("10.8.1.9",)))
    assert (got.changed, got.try_ended) == (True, True) and scene.trial is None


def test_a_trial_without_an_accepted_table_is_invalid_and_a_refusal_is_raised():
    scene = Scene(FakeClock())
    fw = _fw(scene)
    with pytest.raises(HostRefused):
        fw.host_try(HostSpec(ssh_port=22), 60)
    scene.refuse("fw.host_state")
    with pytest.raises(HostRefused):
        fw.host_state()


def test_the_admin_set_is_read_from_what_stands():
    scene = Scene(FakeClock())
    fw = _fw(scene)
    assert fw.host_set("tunnel_admin4").present is False
    fw.host_put(HostSpec(ssh_port=22, tunnel_admin4=("10.8.1.2",)))
    assert fw.host_set("tunnel_admin4").elems == ("10.8.1.2",)


def test_the_helpers_compare_by_meaning():
    assert nets(["10.8.1.5", "10.8.1.5/32"]) == nets(["10.8.1.5"])
    assert ports_of(HostSpec(ssh_port=2200)) == {2200}
    names = Names({"a.example.org": ["198.51.100.1"]})
    names.silent.add("b.example.org")
    assert names.resolve("a.example.org") == ["198.51.100.1"] and names.resolve("c.example.org") == []
    with pytest.raises(OSError):
        names.resolve("b.example.org")
