"""Свой экземпляр резолвера шлюза в договоре и реестре: о юните `awg-gw-dns.service` отвечает чтение привязки модуля
lan, а не перечень юнитов, о системном dnsmasq — никто; каталог экземпляра и юнит — у модуля lan.

Цена ошибки: монитор спрашивает системную службу, которую на шлюзе может вести OMV; свои списки читаются из
каталога, куда обвязка больше не пишет, — и счётчики своих списков молча нулевые.
"""
from __future__ import annotations

import typing

import pytest

from awgbot.core.lan import _res
from awgbot.core.unit import model as unit_model
from awgbot.proto import owners

pytestmark = pytest.mark.unit


def test_own_lists_are_read_in_the_instance_directory():
    assert _res.DNSMASQ_D == "/etc/awg-gw/dns/conf.d"


def test_the_unit_list_names_neither_the_own_resolver_nor_the_system_one():
    """Состояние своего резолвера отдаёт `lan.resolver_bind`; системную службу на шлюзе может вести OMV."""
    names = typing.get_args(unit_model.UnitName)
    assert "awg-gw-dns.service" not in names and "dnsmasq.service" not in names, names


def test_the_registry_gives_the_instance_directory_and_unit_to_lan():
    reg = owners.load()
    for path in ("/etc/awg-gw/dns/dnsmasq.conf", "/etc/awg-gw/dns/conf.d/awg-gw-vpn-user.conf",
                 "/etc/awg-gw/dns/conf.d/awg-gw-peer-services.conf"):
        rec = reg.find("file", path)
        assert rec is not None and rec.owner == "core.lan", (path, rec)
    unit = reg.find("unit", "awg-gw-dns.service")
    assert unit is not None and unit.owner == "core.lan" and "core.unit" not in unit.reads, unit
    assert not reg.may_touch("core.unit", "unit", "awg-gw-dns.service")
    system = reg.find("unit", "dnsmasq.service")
    assert system is not None and "core.unit" not in system.reads, system
