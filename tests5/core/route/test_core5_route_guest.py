"""Транзит в сборке службы хоста для гостевой зоны (`core/guest.py`): таблица транзита зоны,
образы в памяти процесса гостя (каталога состояния нет) либо в каталоге зоны; обвязки
маршрутизации хоста (маршрут по умолчанию, политика шлюза, развёртывание) там нет.

Цена ошибки: образ транзита гостя, который не держится между вызовами, — каждая правка агента
гостя переставляет таблицу заново; каталог, который следующая сборка не читает, — после
перезапуска гостя образ пуст, а ядро зоны держит прежние наборы; развёртывание обвязки хоста
из зоны — гость правит хост сервера.
"""
from __future__ import annotations

import pytest

from awgbot.core.route.model import Members, Rule
from awgbot.proto.errors import ApiError

from tests5.core.fw._nft import Nft
from tests5.core.route._make import MARK
from tests5.kit.core import assembly, contract, outcome

DEV = "10.8.1.2"


@pytest.fixture()
def nft(core_system):
    return Nft(core_system)


def test_the_zone_transit_is_built_and_read_through_the_zone_runner(core_system, core_guest, nft):
    r = core_guest.route
    assert r.dst_ensure(name="vpn_base") is True
    assert r.src_put(name="u_7", addrs=(DEV,)) is True
    assert r.rules_put(rules=(Rule("u_7", "vpn_base"),), mark=MARK) is True
    got = r.state()
    assert got.table is True and got.rules == 1, got
    assert r.members(names=("u_7",)) == (Members("u_7", (DEV,)),)
    assert r.src_put(name="u_7", addrs=(DEV,)) is False, "образ в памяти гостя не держится между вызовами"
    assert core_system.calls() and all(c.cwd == "zone" for c in core_system.calls())


@pytest.mark.parametrize("state, again", [(None, True), ("dir", False)], ids=["memory", "directory"])
def test_the_image_lives_in_memory_or_in_the_zone_directory(core_system, core_zone, nft, state, again):
    folder = core_system.dir("/var/lib/awg-bot-guest/state", 0o700) if state else None
    assembly.guest_host(core_system, core_zone, state=folder).route.src_put(name="u_7", addrs=(DEV,))
    second = assembly.guest_host(core_system, core_zone, state=folder)
    assert second.route.src_put(name="u_7", addrs=(DEV,)) is again, \
        "образ из каталога не прочитан" if state else "образ в памяти пережил сборку"


@pytest.mark.parametrize("name", ["default_route", "default_devs", "link_routes", "link_routes6", "gw_policy",
                                  "gw_policy_put", "provision", "provision_result"])
def test_the_host_binding_is_not_the_zone_s(core_system, core_guest, nft, name):
    with pytest.raises(ApiError) as e:
        getattr(core_guest.route, name)(**contract.sample_args(f"route.{name}"))
    outcome.assert_refusal(e.value, "denied", "class")
    assert core_system.calls() == []
