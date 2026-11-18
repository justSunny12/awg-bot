"""Такт сверки транзита (у процесса — раз в минуту): таблица транзита, снесённая мимо службы
хоста, возвращается из образа; часть политики, не вставшая при правке (линка не было), встаёт,
когда линк поднят; файл списков резолвера, правленный руками, возвращается там, где обвязка
закреплена, и не трогается там, где её нет; ошибка записи файла списков — отказ с путём, а не
сбой исполнителя.

Цена ошибки: такт, не вернувший таблицу транзита, — трафик пользователей к доменам транзита
уходит мимо шлюза до следующей правки агента; маршрут слота, так и не вставший после подъёма
линка, — зонд резерва и адреса в туннеле без пути; такт, вернувший файл списков на хосте после
отката обвязки, — перезапуск резолвера, которого может не быть, раз в минуту.
"""
from __future__ import annotations

import shutil

import pytest

from awgbot.core.route.model import DomainList

from tests5.core.route import _make
from tests5.core.route._make import PINNED, T
from tests5.kit.core import outcome

LISTS = (DomainList("vpn_base", ("gosuslugi.ru", "ozon.ru")),)


@pytest.fixture()
def host(core_system):
    return _make.host(core_system)


def _restarts(system):
    return [c for c in system.calls("systemctl") if "restart" in c.args and any("dnsmasq" in a for a in c.args)]


def test_the_tick_puts_back_a_transit_table_lost_from_the_kernel(core_system, core_as, core_tick, host):
    nft, _ip = host
    core_as("agent").call("route.dst_ensure", name="vpn_base")
    table = _make.transit(nft, "vpn_base")
    nft.drop_table(table)
    assert core_as("cli").call("route.state").table is False
    core_tick()
    assert _make.transit(nft, "vpn_base") == table
    assert core_as("cli").call("route.state").table is True


def test_the_tick_puts_the_slot_route_once_its_link_is_up(core_system, core_as, core_tick, host):
    _nft, ip = host
    got = core_as("agent").call("route.slot_put", table=T, slot=3, link="awggw9", via=None)
    assert [m.why for m in got.missed] == ["no_link"], got
    core_tick()
    assert ip.default_dev(T + 3) is None, "маршрут в линк, которого нет"
    ip.link("awggw9")
    core_tick()
    assert ip.default_dev(T + 3) == "awggw9", "такт не поставил недостающее из образа политики"


def test_the_tick_puts_back_a_lists_file_edited_by_hand_where_the_binding_is_pinned(core_system, core_as, core_tick,
                                                                                      host):
    core_system.file(PINNED, "[Unit]\nDescription=awg-bot routing\n")
    before = core_system.tree("/etc")
    core_as("agent").call("route.domains_put", lists=LISTS)
    [(path, text)] = [(p, d) for p, d in _make.changed_files(before, core_system.tree("/etc")).items()
                      if d is not None and b"gosuslugi.ru" in d]
    core_system.file(path, text + b"server=192.0.2.53\n")
    restarts = len(_restarts(core_system))
    core_tick()
    assert core_system.read(path) == text, "такт не вернул файл списков"
    assert len(_restarts(core_system)) == restarts + 1


def test_where_the_binding_is_not_pinned_the_tick_leaves_the_lists_file_alone(core_system, core_as, core_tick, host):
    before = core_system.tree("/etc")
    core_as("agent").call("route.domains_put", lists=LISTS)
    [(path, text)] = [(p, d) for p, d in _make.changed_files(before, core_system.tree("/etc")).items()
                      if d is not None and b"gosuslugi.ru" in d]
    edited = text + b"# edited\n"
    core_system.file(path, edited)
    restarts = len(_restarts(core_system))
    core_tick()
    assert core_system.read(path) == edited and len(_restarts(core_system)) == restarts


def test_a_lists_file_that_cannot_be_written_is_failed_write_with_a_host_path(core_system, core_as, host):
    shutil.rmtree(core_system.path("/etc/dnsmasq.d"))
    err = core_as("agent").refused("route.domains_put", lists=LISTS)
    outcome.assert_refusal(err, "failed", "write")
    assert str(err.data.get("path", "")).startswith("/etc/"), err.data
    assert _restarts(core_system) == []
