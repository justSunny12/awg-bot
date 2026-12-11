"""Таблица файервола хоста во времени: такт сверки (раз в минуту у процесса) возвращает принятую
таблицу, которую снесли или правили мимо службы хоста; возврат ни тактом, ни на старте не включает
службу nftables (загрузку при старте системы держит юнит поставки).

Цена ошибки: такт, не вернувший снесённую таблицу, — пользователи без маскарада и вход снаружи
без фильтра до следующей команды агента; включённая службой хоста служба nftables стирает все
правила хоста при старте и при обновлении своего пакета.
"""
from __future__ import annotations

import ipaddress
import time

import pytest

from awgbot.core.fw.model import HostPut

from tests5.core.fw import _make
from tests5.core.fw._make import GUARD, SPEC

LIMIT_S = 20.0                     # потолок ожидания события; срок пробы в масштабе — полторы секунды


@pytest.fixture()
def nft(core_system):
    return _make.host(core_system)


@pytest.fixture()
def accepted(core_system, core_as, nft):
    assert core_as("agent").call("fw.host_put", spec=SPEC) == HostPut(True)
    return nft


def _allow4(nft):
    elems = nft.set_elems(GUARD, "ssh_allow4")
    return None if elems is None else sorted(str(ipaddress.ip_network(e, strict=False)) for e in elems)


def _until(cond, what):
    """Ждать события по состоянию подставного ядра — не дольше потолка."""
    deadline = time.monotonic() + LIMIT_S
    while not cond():
        assert time.monotonic() < deadline, f"не дождались: {what}"
        time.sleep(0.02)


# ── срок пробы ───────────────────────────────────────────────────────────────
# ── такт сверки ──────────────────────────────────────────────────────────────
def test_the_tick_puts_back_a_table_lost_from_the_kernel(core_system, core_as, core_tick, accepted):
    accepted.reboot()
    assert core_as("agent").call("fw.host_state").table is False
    core_tick()
    assert _allow4(accepted) == ["203.0.113.7/32"]
    assert core_as("agent").call("fw.host_state").table is True


def test_the_tick_puts_back_the_admin_set_edited_by_hand(core_system, core_as, core_tick, accepted):
    """Набор устройств администратора держит вход по SSH из туннеля в обеих формах: правка
    руками видна такту, хотя файл загрузки не тронут."""
    accepted.edit_set(GUARD, "tunnel_admin4", ["10.8.1.9"])
    core_tick()
    assert accepted.set_elems(GUARD, "tunnel_admin4") == ["10.8.1.2"]


def test_the_tick_puts_back_a_load_file_edited_by_hand(core_system, core_as, core_tick, accepted):
    placed = _make.placed(accepted)[-1]
    load = _make.load_file(core_system, placed)
    core_system.file(load, core_system.read(load) + b"# edited\n")
    assert core_as("agent").call("fw.host_state").in_file is False
    core_tick()
    assert core_system.read(load).decode() == placed
    assert core_as("agent").call("fw.host_state").in_file is True


def test_the_tick_without_an_accepted_table_touches_nothing(core_system, core_as, core_tick, nft):
    core_as("agent").call("fw.host_state")
    core_tick()
    assert nft.changes() == 0 and nft.tables() == []


# ── служба nftables не включается ─────────────────────────────────────────────
def _enables(system):
    return [c.args for c in system.calls("systemctl") if "enable" in c.args]


def test_the_tick_putting_back_a_lost_table_does_not_enable_the_boot_load_again(core_system, core_as, core_tick,
                                                                                accepted):
    accepted.reboot()
    core_tick()
    assert _allow4(accepted) == ["203.0.113.7/32"], "такт не вернул принятую"
    assert _enables(core_system) == [], "служба хоста включала службу nftables"


def test_the_start_putting_back_a_lost_table_does_not_enable_the_boot_load_again(core_system, core_env, nft):
    first, agent = _make.restarted(core_env)
    try:
        agent.call("fw.host_put", spec=SPEC)
    finally:
        first.close()
    nft.reboot()
    again, agent = _make.restarted(core_env)
    try:
        assert agent.call("fw.host_state").table is True, "старт не вернул принятую"
        assert _enables(core_system) == [], "служба хоста включала службу nftables"
    finally:
        again.close()


def test_the_tick_putting_back_a_table_whose_load_file_is_gone_does_not_enable_the_service(core_system, core_as,
                                                                                            core_tick, accepted):
    """Файла загрузки не было — возврат принятой кладёт его заново, а службу nftables не включает и
    общий конфиг nftables не заводит."""
    load = _make.load_file(core_system, _make.placed(accepted)[-1])
    core_system.remove(load)
    accepted.reboot()
    core_tick()
    assert _allow4(accepted) == ["203.0.113.7/32"], "такт не вернул принятую"
    assert core_system.exists(load), "такт не положил файл загрузки"
    assert _enables(core_system) == [], "служба хоста включала службу nftables"
    assert not core_system.exists(_make.NFT_CONF), "служба хоста завела общий конфиг nftables"
