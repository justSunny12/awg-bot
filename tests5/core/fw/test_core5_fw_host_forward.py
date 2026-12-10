"""Разрешения пересылки подсетей пользователей в чужой цепочке `filter FORWARD`: служба хоста
ставит их вместе с таблицей защиты при чужом запрете, с транзитом и без, возвращает тактом и не
дублирует; чтение, которое не удалось, и отказ записи цепочку не трогают и говорят строкой
журнала раз на смену исхода; команде достаётся только остаток её класса времени по часам.

Цена ошибки: без разрешения под ufw или docker у пользователей VPN нет интернета; дубль на
каждом такте — цепочка растёт раз в минуту; строка без метки — удаление установки не отличит её
от чужой; «не прочиталось», принятое за «запрета нет» или «строк нет», — правка вслепую; команда
дольше своего класса — агент получает «срок вышел» при поставленной таблице.
"""
from __future__ import annotations

import logging
from dataclasses import replace

import pytest

from awgbot.common import timeouts
from awgbot.core.fw.host import forward, guard, kernel
from awgbot.core.fw.model import HostPut

from tests5.core.fw import _make
from tests5.core.fw._ipt import Ipt
from tests5.core.fw._make import SPEC

NET = "10.8.1.0/24"
NET2 = "10.9.0.0/24"
UFW = ["-j ufw-before-logging-forward", "-j ufw-before-forward", "-j ufw-after-forward"]


def ours(flag: str, net: str = NET) -> str:
    return f"{flag} {net} -m comment --comment awg-bot -j ACCEPT"


PAIR = [ours("-s"), ours("-d")]


@pytest.fixture()
def nft(core_system):
    return _make.host(core_system)


def _put(core_as, spec=SPEC, changed=True):
    assert core_as("agent").call("fw.host_put", spec=spec) == HostPut(changed)


def _settle(core_as, core_tick, spec=SPEC):
    """Новая таблица: команде на разрешения срока не остаётся — их ставит ближайший такт."""
    _put(core_as, spec)
    core_tick()


def _forward_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "FORWARD" in r.getMessage()]


# ── постановка ───────────────────────────────────────────────────────────────
def test_foreign_drop_gets_both_marked_permits_above_the_foreign_rules(core_system, core_as, core_tick, nft):
    ipt = Ipt(core_system, "DROP", UFW)
    _settle(core_as, core_tick)
    assert ipt.rules() == [*PAIR, *UFW]


def test_each_tunnel_subnet_gets_its_pair_and_the_chain_order_is_final(core_system, core_as, core_tick, nft):
    ipt = Ipt(core_system, "DROP", UFW)
    _settle(core_as, core_tick, replace(SPEC, tunnel_nets4=(NET, NET2)))
    assert ipt.rules() == [*PAIR, ours("-s", NET2), ours("-d", NET2), *UFW]


def test_foreign_accept_policy_is_left_alone(core_system, core_as, core_tick, nft):
    ipt = Ipt(core_system, "ACCEPT", UFW)
    _settle(core_as, core_tick)
    core_tick()
    assert ipt.rules() == UFW and ipt.inserts() == []


def test_without_iptables_the_table_still_goes_in_and_nothing_is_logged(core_system, core_as, core_tick, nft,
                                                                        caplog):
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        _settle(core_as, core_tick)
        _put(core_as, changed=False)
        core_tick()
    assert core_as("agent").call("fw.host_state").table is True
    assert not core_system.calls("iptables")
    assert _forward_lines(caplog) == []


def test_an_unread_chain_is_not_touched_and_logged_once(core_system, core_as, core_tick, nft, caplog):
    ipt = Ipt(core_system, "DROP", UFW)
    ipt.fail()
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        _settle(core_as, core_tick)
        core_tick()
    assert ipt.rules() == UFW and ipt.inserts() == []
    assert len(_forward_lines(caplog)) == 1, caplog.records
    ipt.heal()
    core_tick()
    assert ipt.rules() == [*PAIR, *UFW]


def test_an_unknown_exit_code_is_unread_not_no_policy(core_system, core_as, core_tick, nft, caplog):
    ipt = Ipt(core_system, "DROP", UFW)
    ipt.fail(code=1, err="iptables v1.8.10 (nf_tables): table `filter' is incompatible, use 'nft' tool.\n")
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        _settle(core_as, core_tick)
    ipt.heal()
    assert ipt.rules() == UFW and ipt.inserts() == []
    assert _forward_lines(caplog), caplog.records


# ── отказ записи ─────────────────────────────────────────────────────────────
def test_a_refused_insert_does_not_fail_the_command_and_the_tick_puts_it(core_system, core_as, core_tick, nft,
                                                                          caplog):
    """Чтение идёт, а вставку цепочка отвергает: команда отвечает как обычно, строка журнала —
    одна на смену исхода, разрешения ставит такт, как только запись проходит."""
    ipt = Ipt(core_system, "DROP", UFW)
    ipt.fail(ops=("-I",))
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        _put(core_as)
        _put(core_as, changed=False)
        core_tick()
        core_tick()
    assert ipt.rules() == UFW
    assert len(_forward_lines(caplog)) == 1, caplog.records
    ipt.heal()
    core_tick()
    assert ipt.rules() == [*PAIR, *UFW]


# ── срок команды ─────────────────────────────────────────────────────────────
@pytest.fixture()
def clock(monkeypatch):
    """Часы срока команды службы хоста: стоят, пока тест их не двинет."""
    now = [1000.0]
    monkeypatch.setattr(guard, "_now", lambda: now[0])
    return now


def _slow_accept(monkeypatch, clock, seconds):
    real = kernel.HostTable.accept

    def slow(self, text, *, pin=True):
        real(self, text, pin=pin)
        clock[0] += seconds
    monkeypatch.setattr(kernel.HostTable, "accept", slow)


def test_a_new_table_put_quickly_gets_its_permits_in_the_same_command(core_system, core_as, nft, clock):
    ipt = Ipt(core_system, "DROP", UFW)
    _put(core_as)
    assert ipt.rules() == [*PAIR, *UFW]


def test_a_slow_table_leaves_the_permits_to_the_tick(core_system, core_as, core_tick, nft, clock, monkeypatch):
    """Постановка таблицы съела срок команды: цепочку команда не читает, разрешения ставит такт."""
    _slow_accept(monkeypatch, clock, timeouts.LOCAL_APPLY - guard.ANSWER_S - forward.READ_S + 1.0)
    ipt = Ipt(core_system, "DROP", UFW)
    _put(core_as)
    assert ipt.calls() == []
    core_tick()
    assert ipt.rules() == [*PAIR, *UFW]


def test_the_wait_for_the_lock_counts_against_the_command(core_system, core_as, core_tick, nft, clock,
                                                           monkeypatch):
    """Срок — от входа в команду, до ожидания замка: долгое ожидание тоже съедает остаток."""
    from awgbot.core.os import gate
    real = gate.Gate.__enter__

    def slow(self):
        clock[0] += timeouts.LOCAL_APPLY - guard.ANSWER_S - forward.READ_S + 1.0
        return real(self)
    ipt = Ipt(core_system, "DROP", UFW)
    _put(core_as)
    ipt.set(rules=UFW)
    monkeypatch.setattr(gate.Gate, "__enter__", slow)
    _put(core_as, changed=False)
    assert ipt.rules() == UFW
    monkeypatch.undo()
    core_tick()
    assert ipt.rules() == [*PAIR, *UFW]


def test_every_program_taking_its_whole_ceiling_still_fits_the_class(core_system, core_as, core_tick, nft, clock,
                                                                     monkeypatch):
    """Худший случай: каждая программа iptables идёт весь свой потолок, таблица — почти весь класс.
    Команда кончается в пределах класса без запаса на ответ; что не уместилось — такту."""
    _slow_accept(monkeypatch, clock, timeouts.LOCAL_APPLY - guard.ANSWER_S - forward.READ_S - forward.WRITE_S)
    real = forward.xtables.run

    def run(host, args, *, timeout, ok=(0,)):
        clock[0] += timeout
        return real(host, args, timeout=timeout, ok=ok)
    monkeypatch.setattr(forward.xtables, "run", run)
    ipt = Ipt(core_system, "DROP", UFW)
    start = clock[0]
    _put(core_as)
    assert clock[0] - start <= timeouts.LOCAL_APPLY - guard.ANSWER_S
    assert ipt.rules() == [ours("-s"), *UFW]
    core_tick()
    assert ipt.rules() == [*PAIR, *UFW]


def test_the_same_table_puts_permits_too(core_system, core_as, nft, clock):
    many = tuple(f"10.{20 + i}.0.0/24" for i in range(8))
    spec = replace(SPEC, tunnel_nets4=many)
    ipt = Ipt(core_system, "DROP", UFW)
    _put(core_as, spec)
    ipt.set(rules=UFW)
    _put(core_as, spec, changed=False)
    assert ipt.rules() == [ours(f, n) for n in many for f in ("-s", "-d")] + UFW


# ── такт ─────────────────────────────────────────────────────────────────────
def test_the_tick_puts_back_permits_removed_by_hand(core_system, core_as, core_tick, nft):
    ipt = Ipt(core_system, "DROP", UFW)
    _settle(core_as, core_tick)
    ipt.set(rules=UFW)
    core_tick()
    assert ipt.rules() == [*PAIR, *UFW]


def test_a_repeated_tick_adds_no_second_copy(core_system, core_as, core_tick, nft):
    ipt = Ipt(core_system, "DROP", UFW)
    _settle(core_as, core_tick)
    core_tick()
    _put(core_as, changed=False)
    core_tick()
    assert ipt.rules() == [*PAIR, *UFW]
    assert len(ipt.inserts()) == 2


def test_a_foreign_unmarked_permit_of_the_same_shape_is_not_ours(core_system, core_as, core_tick, nft):
    """Тот же ACCEPT без метки ставит AmneziaWG (PostUp): он чужой — свой ставится рядом, чужой
    остаётся."""
    foreign = f"-s {NET} -j ACCEPT"
    ipt = Ipt(core_system, "DROP", [foreign, *UFW])
    _settle(core_as, core_tick)
    assert ipt.rules() == [*PAIR, foreign, *UFW]


def test_the_policy_turning_drop_later_is_caught_by_the_tick(core_system, core_as, core_tick, nft):
    ipt = Ipt(core_system, "ACCEPT", UFW)
    _settle(core_as, core_tick)
    ipt.set(policy="DROP")                                # ufw включили после постановки таблицы
    core_tick()
    assert ipt.rules() == [*PAIR, *UFW]


def test_the_start_of_the_host_service_puts_permits_back(core_system, core_as, core_tick, core_env, nft):
    ipt = Ipt(core_system, "DROP", UFW)
    _settle(core_as, core_tick)
    ipt.set(rules=UFW)
    lazy, caller = _make.restarted(core_env)
    try:
        caller.call("fw.host_state")
        assert ipt.rules() == [*PAIR, *UFW]
    finally:
        lazy.close()
