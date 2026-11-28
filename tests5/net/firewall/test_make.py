"""Самопроверка обвязки стенда firewall: подставная служба хоста таблицы ведёт себя по договору `core.fw`.

Цена ошибки: тест модуля зелёный потому, что подставная служба хоста называет поставленной ту же таблицу или
не отказывает, когда велено, — и дефект модуля получает печать «проверено».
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


def test_another_table_is_placed_and_the_same_one_is_not():
    scene = Scene(FakeClock())
    fw = _fw(scene)
    accepted = HostSpec(ssh_port=22)
    assert fw.host_put(accepted).changed is True
    assert fw.host_put(accepted).changed is False
    assert fw.host_put(HostSpec(ssh_port=22, tunnel_admin4=("10.8.1.9",))).changed is True


def test_a_refusal_is_raised():
    scene = Scene(FakeClock())
    fw = _fw(scene)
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
