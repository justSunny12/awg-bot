"""Такт `dns`: отказ чтения файла записей резолвера администратора не отменяет возврат таблицы перехвата DNS — таблица
встаёт, а отказ записей поднимается, когда отработали обе части.

Цена ошибки: файл записей не читается (каталог на его месте, правка руками раздула его сверх предела) — снесённую
таблицу перехвата такт не возвращает до перезагрузки: DNS пользователей идёт мимо своего резолвера, DoT не
отсекается, и ни одной строки о том, почему.
"""
from __future__ import annotations

import pytest

from awgbot.core.dns.model import SmbService
from awgbot.core.route.model import HostParams
from awgbot.proto.errors import ApiError

from tests5.core.dns._make import ADMIN_CONF, ADMIN_DIR, DEPLOYED_UNIT, INTERCEPT_SCRIPT
from tests5.core.fw._nft import Nft
from tests5.core.route._make import changed_files

NAS = SmbService("NASPi5", "naspi5", "10.240.1.10", 445)
PARAMS = HostParams(subnet="10.8.1.0/24", dns1="10.8.1.1", dns2=None, admin_dns="10.255.53.53", iface="awg0")


@pytest.fixture()
def nft(core_system):
    return Nft(core_system)


def _records_file(core_system, core_as) -> str:
    """Записи резолвера администратора приняты; ответ — путь их файла (новый файл под каталогом экземпляра)."""
    core_system.file(ADMIN_CONF, "listen-address=10.255.53.53\nserver=10.8.1.1\n")
    core_system.program("dnsmasq", out="dnsmasq: syntax check OK.\n")
    core_system.program("systemctl", out="active\n")
    before = core_system.tree(ADMIN_DIR)
    core_as("agent").call("dns.records_put", services=(NAS,), nets=("10.8.1.0/24",), digest="0123456789abcdef")
    [path] = [p for p, d in changed_files(before, core_system.tree(ADMIN_DIR)).items() if d is not None]
    return core_system.logical(path)


def test_an_unreadable_records_file_does_not_stop_the_tick_from_setting_the_intercept_table(core_system, core_as,
                                                                                           core_built, nft):
    records = _records_file(core_system, core_as)
    core_system.file(DEPLOYED_UNIT, "[Unit]\nDescription=awg-bot routing\n")
    core_system.script(INTERCEPT_SCRIPT)
    core_system.program(INTERCEPT_SCRIPT, out="ok\n", install=False)
    core_system.dir("/etc/awg-bot/core")
    core_as("agent").call("route.host_put", params=PARAMS)
    core_system.remove(records)
    core_system.dir(records)                         # файл записей на месте не читается
    before = len(core_system.calls(INTERCEPT_SCRIPT))
    with pytest.raises(ApiError) as ei:
        core_built.core.check()
    assert len(core_system.calls(INTERCEPT_SCRIPT)) == before + 1, \
        "отказ чтения записей отменил возврат таблицы перехвата"
    err = ei.value
    assert (err.name, (err.data or {}).get("why")) == ("failed", "read"), err
    assert core_system.logical((err.data or {}).get("path", "")) == records, "поднят не отказ записей"
