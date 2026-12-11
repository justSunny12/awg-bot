"""Такт сверки транзита (у процесса — раз в минуту): таблица транзита, снесённая мимо службы
хоста, возвращается из образа; часть политики, не вставшая при правке (линка не было), встаёт,
когда линк поднят; файл списков резолвера, правленный руками, возвращается там, где обвязка
закреплена, и не трогается там, где её нет; ошибка записи файла списков — отказ с путём, а не
сбой исполнителя.

Цена ошибки: такт, не вернувший таблицу транзита, — трафик пользователей к доменам транзита
уходит мимо шлюза до следующей правки агента; маршрут слота, так и не вставший после подъёма
линка, — зонд резервного слота и адреса в туннеле без пути; такт, вернувший файл списков на хосте после
отката обвязки, — перезапуск резолвера, которого может не быть, раз в минуту.
"""
from __future__ import annotations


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
    return [c for c in system.calls("systemctl") if "restart" in c.args and _make.RESOLVER_UNIT in c.args]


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


def test_a_lists_file_that_cannot_be_written_is_failed_write_with_a_host_path(core_system, core_as, host, monkeypatch):
    # каталог дополнений, которого нет, служба хоста заводит сама (test_core5_route_lists); запись не удаётся и
    # от root — на месте промежуточного файла записи лежит каталог
    from tests5.core.iface._make import stop_writes
    stop_writes(core_system, _make.CONF_D + "/awgbot-routing.conf", monkeypatch)
    err = core_as("agent").refused("route.domains_put", lists=LISTS)
    outcome.assert_refusal(err, "failed", "write")
    assert str(err.data.get("path", "")).startswith("/etc/"), err.data
    assert _restarts(core_system) == []


# ── старт: части изолированы, снимок наученного не затирается неудачным возвратом ──
LEARNED = ("203.0.113.5", "203.0.113.6")


def _reboot(nft, ip):
    """Перезагрузка хоста: в ядре ни таблиц, ни правил политики, ни маршрутов таблиц фичи."""
    from tests5.core.route import _ip
    nft.reboot()
    with _ip._locked(ip.state) as w:
        w["rules"] = []
        w["routes"] = {k: v for k, v in w["routes"].items() if k == "main"}


def test_a_transit_table_that_fails_on_start_does_not_cancel_the_policy(core_system, core_env, core_as, host):
    """Таблица транзита не встала на старте (отказ или срок `nft`) — правила политики и маршруты
    таблиц всё равно ставятся сразу, а не ждут первого такта: иначе помеченный трафик идёт мимо
    шлюза всё это время."""
    nft, ip = host
    agent = core_as("agent")
    agent.call("route.dst_ensure", name="vpn_base")
    agent.call("route.rule_put", table=T, mark=_make.MARK)
    assert ip.fwmark_tables()
    _reboot(nft, ip)
    assert ip.fwmark_tables() == []
    nft.fail("load")
    lazy, again = _make.restarted(core_env)
    try:
        again.call("route.policy_state")
        assert ip.fwmark_tables(), "отказ таблицы на старте отменил постановку политики"
    finally:
        lazy.close()


def test_a_failed_return_of_learned_addresses_does_not_overwrite_their_snapshot(core_system, core_env, core_as, host):
    """Возврат наученного на старте не прошёл — первый такт не пишет в снимок полупустые наборы:
    после следующей перезагрузки наученное возвращается."""
    nft, ip = host
    core_as("agent").call("route.dst_ensure", name="vpn_base")
    nft.edit_set(_make.transit(nft, "vpn_base"), "vpn_base", LEARNED)
    before, prior = _make.restarted(core_env)      # жизнь до перезагрузки: снимок ложится при остановке
    prior.call("route.state")
    before.close()
    _reboot(nft, ip)
    nft.fail("load", match=LEARNED[0])              # возврат наученного отказывает, таблица встаёт
    after, again = _make.restarted(core_env)
    try:
        again.call("route.state")
        assert not nft.set_elems(_make.transit(nft, "vpn_base"), "vpn_base")
        after.tick()                                # первый такт после старта
    finally:
        after.close()
    nft.heal()
    _reboot(nft, ip)
    later_core, later = _make.restarted(core_env)
    try:
        later.call("route.state")
        assert sorted(nft.set_elems(_make.transit(nft, "vpn_base"), "vpn_base") or ()) == sorted(LEARNED), \
            "снимок наученного затёрт составом ядра после неудачного возврата"
    finally:
        later_core.close()
