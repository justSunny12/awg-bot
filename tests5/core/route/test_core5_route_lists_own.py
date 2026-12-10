"""Списки доменов — дополнение своего экземпляра резолвера пользователей: файл — в его каталоге
дополнений, проверка — его главным файлом, применение — перезапуском его юнита.

Цена ошибки: проверка каталогом системного dnsmasq или самим файлом списков — повтор ключа между
файлами экземпляра проходит проверку, а перезапуск роняет DNS у всех пользователей; запись в
`/etc/dnsmasq.d` или перезапуск системной службы dnsmasq — чужая служба перенастроена и поднята нами.
"""
from __future__ import annotations

import pytest

from awgbot.core.route.model import DomainList

from tests5.core.route import _make

LISTS = (DomainList("vpn_base", ("gosuslugi.ru", "ozon.ru")),)


@pytest.fixture()
def k(core_system):
    nft, _ip = _make.host(core_system)
    return nft


def test_lists_are_checked_by_the_main_file_and_applied_by_the_own_unit_only(core_system, core_as, k):
    agent = core_as("agent")
    agent.call("route.dst_ensure", name="vpn_base")
    before = core_system.tree("/etc")
    assert agent.call("route.domains_put", lists=LISTS) is True
    changed = _make.changed_files(before, core_system.tree("/etc"))
    assert changed and all(p.startswith(_make.CONF_D + "/") for p in changed), sorted(changed)
    tests = [list(c.args) for c in core_system.calls("dnsmasq") if "--test" in c.args]
    assert tests == [["--test", "--conf-file=" + _make.MAIN_CONF]], tests
    units = [list(c.args) for c in core_system.calls("systemctl")]
    assert ["restart", _make.RESOLVER_UNIT] in units, units
    assert not [a for a in units if any(x in ("dnsmasq", "dnsmasq.service") for x in a)], units

