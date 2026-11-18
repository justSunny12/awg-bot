"""Таблица файервола хоста во времени: проба кончается по сроку сама, такт сверки (раз в минуту
у процесса) возвращает принятую таблицу, которую снесли или правили мимо службы хоста, и
доводит возврат пробы, который не встал; закрепление загрузки при старте, которое не вышло, —
строка журнала, а не отказ постановки.

Сроки пробы идут в множителе сроков процесса (`core_fast`): тест ждёт события — принятой
таблицы в ядре, — а не минут по часам.

Цена ошибки: проба, не вернувшая принятую по сроку, оставляет непроверенный фильтр в ядре без
срока — а он мог запереть вход; такт, не вернувший снесённую таблицу, — пользователи без
маскарада и вход снаружи без фильтра до следующей команды агента; такт, вернувший принятую
посреди пробы, — человек проверяет вход не на той таблице; отказ `systemctl enable`, ставший
отказом постановки, — таблица стоит, а агент считает её не поставленной и ставит снова на
каждом такте.
"""
from __future__ import annotations

import ipaddress
import time

import pytest

from awgbot.core.fw.model import TRY_MIN, HostPut

from tests5.core.fw import _make
from tests5.core.fw._make import GUARD, SPEC, TRY

LIMIT_S = 20.0                     # потолок ожидания события; срок пробы в масштабе — полторы секунды


@pytest.fixture()
def nft(core_system):
    return _make.host(core_system)


@pytest.fixture()
def accepted(core_system, core_as, nft):
    assert core_as("agent").call("fw.host_put", spec=SPEC) == HostPut(True, False)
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
def test_at_the_end_of_its_term_the_trial_gives_the_kernel_back_to_the_accepted_table(core_system, core_fast,
                                                                                       core_as, accepted):
    agent = core_as("agent")
    agent.call("fw.host_try", spec=TRY, seconds=TRY_MIN)
    assert _allow4(accepted) == ["198.51.100.9/32"]
    _until(lambda: _allow4(accepted) == ["203.0.113.7/32"], "принятая таблица после срока пробы")
    state = agent.call("fw.host_state")
    assert (state.try_left, state.try_over) == (0, False), state
    assert agent.call("fw.host_try_end") is False, "проба числится после своего срока"


def test_a_trial_whose_accepted_table_did_not_come_back_reads_over_and_the_tick_finishes_it(core_system, core_fast,
                                                                                            core_as, core_tick,
                                                                                            accepted):
    agent = core_as("agent")
    agent.call("fw.host_try", spec=TRY, seconds=TRY_MIN)
    accepted.fail("load", match="203.0.113.7")               # принятая (её вайтлист) ядром не принимается
    _until(lambda: any("203.0.113.7" in (e["text"] or "") and not e["ok"] for e in accepted.loads(check=False)),
           "попытка вернуть принятую по сроку")
    state = agent.call("fw.host_state")
    assert state.try_over is True and state.try_left == 0, state
    assert _allow4(accepted) == ["198.51.100.9/32"], "в ядре не пробная таблица"
    accepted.heal()
    core_tick()
    assert _allow4(accepted) == ["203.0.113.7/32"], "такт не вернул принятую"
    state = agent.call("fw.host_state")
    assert (state.try_left, state.try_over) == (0, False), state


def test_the_tick_inside_the_trial_window_leaves_the_trial_alone(core_system, core_as, core_tick, accepted):
    agent = core_as("agent")
    agent.call("fw.host_try", spec=TRY, seconds=600)
    core_tick()
    assert _allow4(accepted) == ["198.51.100.9/32"], "такт снял пробу до её срока"
    assert agent.call("fw.host_state").try_left > 0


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


# ── закрепление при старте ───────────────────────────────────────────────────
def test_a_failed_enable_of_the_boot_load_is_not_a_refusal_of_the_put(core_system, core_as, nft):
    """Таблица встала в ядро и в файл; служба nftables не включилась — постановка всё равно
    удалась (перезагрузку таблица может не пережить — об этом журнал службы хоста)."""
    core_system.program("systemctl", code=1, err="Failed to enable unit: Unit file nftables.service does not exist.\n",
                        has=["enable"])
    assert core_as("agent").call("fw.host_put", spec=SPEC) == HostPut(True, False)
    assert _allow4(nft) == ["203.0.113.7/32"]
    assert _make.load_file(core_system, _make.placed(nft)[-1]) is not None
    assert any("enable" in c.args for c in core_system.calls("systemctl")), "включить загрузку не пытались"


def _enables(system):
    return [c.args for c in system.calls("systemctl") if "enable" in c.args]


def test_the_tick_putting_back_a_lost_table_does_not_enable_the_boot_load_again(core_system, core_as, core_tick,
                                                                                accepted):
    """Закрепление загрузки — на команде постановки и при первой; возврат принятой сверкой при
    стоящем файле загрузки службу nftables не включает (как прежде: возврат её не трогал)."""
    before = len(_enables(core_system))
    assert before >= 1, "первая постановка не закрепила загрузку"
    accepted.reboot()
    core_tick()
    assert _allow4(accepted) == ["203.0.113.7/32"], "такт не вернул принятую"
    assert len(_enables(core_system)) == before, "возврат принятой тактом включал службу nftables"


def test_the_start_putting_back_a_lost_table_does_not_enable_the_boot_load_again(core_system, core_env, nft):
    first, agent = _make.restarted(core_env)
    try:
        agent.call("fw.host_put", spec=SPEC)
    finally:
        first.close()
    before = len(_enables(core_system))
    nft.reboot()
    again, agent = _make.restarted(core_env)
    try:
        assert agent.call("fw.host_state").table is True, "старт не вернул принятую"
        assert len(_enables(core_system)) == before, "возврат принятой на старте включал службу nftables"
    finally:
        again.close()


def test_the_tick_putting_back_a_table_whose_load_file_is_gone_pins_the_boot_load(core_system, core_as, core_tick,
                                                                                   accepted):
    """Файла загрузки не было — возврат принятой и есть первая постановка: загрузка закрепляется."""
    before = len(_enables(core_system))
    core_system.remove(_make.load_file(core_system, _make.placed(accepted)[-1]))
    accepted.reboot()
    core_tick()
    assert _allow4(accepted) == ["203.0.113.7/32"], "такт не вернул принятую"
    assert len(_enables(core_system)) == before + 1, "первая постановка тактом не закрепила загрузку"
