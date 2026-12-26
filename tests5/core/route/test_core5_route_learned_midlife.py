"""Снимок наученных адресов транзита посреди жизни процесса: таблицу транзита снесли, она вернулась, а возврат
наученного в наборы отказал, — следующий такт снимка прежнего снимка не затирает: ни после возврата тактом, ни
после правки образа.

Цена ошибки: `nft flush ruleset` или перезапуск чужой службы nftables на долгоживущем сервере, неудачный возврат
сотен тысяч адресов — и ближайший такт снимка пишет пустые наборы: наученное пропало насовсем, транзит «холодный»
до истечения кэшей резолвера и устройств.
"""
from __future__ import annotations

import json

import pytest

from awgbot.core.route import ops

from tests5.core.route import _make
from tests5.kit.core.system import CORE_STATE

LEARNED = ("203.0.113.5", "203.0.113.6")


@pytest.fixture()
def nft(core_system, monkeypatch):
    nft, _ip = _make.host(core_system)
    monkeypatch.setattr(ops, "LEARNED_EVERY_S", 0.0)    # каждый такт — такт снимка
    return nft


def _snapshot(system) -> list[str]:
    [data] = [d for p, d in system.tree(CORE_STATE).items() if p.endswith("route-learned.json")]
    return sorted(json.loads(data)["sets"]["vpn_base"])


def _learned(core_system, core_as, core_tick, nft) -> str:
    """Процесс живёт, снимок полон: такт снимка записал наученное."""
    core_as("agent").call("route.dst_ensure", name="vpn_base")
    table = _make.transit(nft, "vpn_base")
    nft.edit_set(table, "vpn_base", LEARNED)
    core_tick()
    assert _snapshot(core_system) == sorted(LEARNED)
    return table


def test_a_failed_return_by_the_tick_does_not_overwrite_the_snapshot(core_system, core_as, core_tick, nft):
    table = _learned(core_system, core_as, core_tick, nft)
    nft.drop_table(table)
    nft.fail("load", match=LEARNED[0])                 # таблица встаёт, наученное в наборы — нет
    core_tick()
    assert _make.transit(nft, "vpn_base") == table, "такт не вернул таблицу"
    assert not nft.set_elems(table, "vpn_base")
    core_tick()                                         # такт снимка над пустыми наборами
    assert _snapshot(core_system) == sorted(LEARNED), "снимок затёрт пустыми наборами после неудачного возврата"


def test_a_failed_return_by_an_edit_does_not_overwrite_the_snapshot(core_system, core_as, core_tick, nft):
    table = _learned(core_system, core_as, core_tick, nft)
    nft.drop_table(table)
    nft.fail("load", match=LEARNED[0])
    core_as("agent").call("route.dst_ensure", name="vpn_all")     # правка образа ставит таблицу заново
    key = _make.transit(nft, "vpn_base")
    assert not nft.set_elems(key, "vpn_base")
    core_tick()
    assert _snapshot(core_system) == sorted(LEARNED), "снимок затёрт пустыми наборами после неудачного возврата"
