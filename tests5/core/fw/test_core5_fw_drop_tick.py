"""Такт блокировок адресов (`fw.drop_put`): список, снесённый из ядра мимо службы хоста (`nft flush ruleset`,
перезапуск чужой службы nftables) или правленный руками, такт возвращает сам — не дожидаясь команды агента.

Цена ошибки: после сноса таблицы закрытые устройства снова ходят через сервер, пока агент не пришлёт новый список, а
он шлёт только при смене списка — то есть до следующей блокировки.
"""
from __future__ import annotations

import pytest

from tests5.core.fw import _make

A, B = "198.51.100.7", "198.51.100.8"


@pytest.fixture()
def nft(core_system):
    return _make.host(core_system)


def _dropping(nft, key, name):
    t = nft.table(key)
    return t is not None and any(c["hook"] == "forward" and any(f"@{name}" in r and "drop" in r.split()
                                                                for r in c["rules"]) for c in t["chains"].values())


def test_the_tick_puts_a_dropped_list_back_into_the_kernel(core_system, core_as, core_tick, nft):
    core_as("agent").call("fw.drop_put", addrs=(A, B), gen=1)
    key, name = nft.find_set(A)
    nft.drop_table(key)
    core_tick()
    assert sorted(nft.set_elems(key, name) or ()) == [A, B], "такт не вернул снесённый список"
    assert _dropping(nft, key, name), "набор вернулся, а пересылку с его адресов ничто не роняет"


def test_the_tick_puts_back_a_list_edited_by_hand(core_system, core_as, core_tick, nft):
    core_as("agent").call("fw.drop_put", addrs=(A, B), gen=1)
    key, name = nft.find_set(A)
    nft.edit_set(key, name, [A])
    core_tick()
    assert sorted(nft.set_elems(key, name) or ()) == [A, B], "такт не вернул список, правленный руками"
