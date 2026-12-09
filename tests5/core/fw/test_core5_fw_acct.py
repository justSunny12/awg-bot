"""`fw.acct_get`, `fw.acct_put` — таблица учёта РФ-трафика `inet awg_bot_acct`: итоговые
счётчики направлений, счётчики устройств и карты «адрес → счётчик».

Цена ошибки: показания, сброшенные при правке состава, — трафик месяца у пользователей
обнуляется на каждом новом устройстве; «таблицу не прочитать», отданное как «таблицы нет», —
агент ставит учёт заново и сбрасывает счётчики; правка, не прошедшая проверку, оставившая
полтаблицы, — учёт молча считает не тех; учёт без линков, тронувший ядро, — пустая таблица на
сервере без шлюзов на каждом такте.
"""
from __future__ import annotations

import pytest

from awgbot.core.fw.model import ACCT_DN, ACCT_RULES, ACCT_UP, AcctDevice

from tests5.core.fw import _make
from tests5.core.fw._make import ACCT
from tests5.kit.core import outcome

LINKS = ("awglink1",)
SUBS = ("10.8.1.0/24",)
D1, D2 = AcctDevice(1, "10.8.1.2"), AcctDevice(2, "10.8.1.3")


@pytest.fixture()
def nft(core_system):
    return _make.host(core_system)


def _put(core_as, devices=(D1,), *, links=LINKS):
    return core_as("agent").call("fw.acct_put", links=links, subnets=SUBS, devices=devices)


def test_without_the_table_there_is_no_image(core_system, core_as, nft):
    assert core_as("agent").call("fw.acct_get") is None


def test_the_first_put_builds_totals_devices_and_maps(core_system, core_as, nft):
    assert _put(core_as, (D1, D2)) is True
    got = core_as("agent").call("fw.acct_get")
    assert {ACCT_UP, ACCT_DN, "d1_up", "d1_dn", "d2_up", "d2_dn"} <= set(got.counters), got.counters
    assert got.up == {"10.8.1.2": "d1_up", "10.8.1.3": "d2_up"}, got.up
    assert got.dn == {"10.8.1.2": "d1_dn", "10.8.1.3": "d2_dn"}, got.dn
    assert got.rules == ACCT_RULES, got.rules
    assert got.handle > 0
    assert nft.table(ACCT) is not None


def test_the_table_holds_only_the_totals_and_the_device_counters(core_system, core_as, nft):
    """Именованный счётчик, которого никто не читает, копится в ядре и в ответе `acct_get` — лишний счёт."""
    _put(core_as, (D1, D2), links=("awglink1", "awglink2"))
    got = core_as("agent").call("fw.acct_get")
    assert set(got.counters) == {ACCT_UP, ACCT_DN, "d1_up", "d1_dn", "d2_up", "d2_dn"}, got.counters
    assert got.rules == ACCT_RULES, got.rules


def test_the_same_composition_touches_nothing(core_system, core_as, nft):
    _put(core_as, (D1, D2))
    before = nft.changes()
    assert _put(core_as, (D2, D1)) is False
    assert nft.changes() == before


def test_without_links_there_is_no_accounting_and_the_kernel_is_not_touched(core_system, core_as, nft):
    assert _put(core_as, links=()) is False
    assert nft.changes() == 0 and nft.table(ACCT) is None


def test_readings_are_not_reset_by_a_change_of_composition(core_system, core_as, nft):
    _put(core_as, (D1,))
    nft.counter_add(ACCT, "d1_up", 123456)
    nft.counter_add(ACCT, ACCT_UP, 999)
    handle = core_as("agent").call("fw.acct_get").handle
    assert _put(core_as, (D1, D2)) is True
    got = core_as("agent").call("fw.acct_get")
    assert got.counters["d1_up"] == 123456 and got.counters[ACCT_UP] == 999, got.counters
    assert got.handle == handle, "таблица пересоздана — показания жили бы до первой правки"
    assert got.up["10.8.1.3"] == "d2_up"


def test_a_gone_device_loses_its_counters_and_map_entries(core_system, core_as, nft):
    _put(core_as, (D1, D2))
    assert _put(core_as, (D1,)) is True
    got = core_as("agent").call("fw.acct_get")
    assert "d2_up" not in got.counters and "10.8.1.3" not in got.up and "10.8.1.3" not in got.dn, got


def test_a_check_refusal_is_failed_check_and_the_table_stays(core_system, core_as, nft):
    _put(core_as, (D1,))
    before = core_as("agent").call("fw.acct_get")
    nft.fail("check", err="Error: syntax error, unexpected counter\n")
    err = core_as("agent").refused("fw.acct_put", links=LINKS, subnets=SUBS, devices=(D1, D2))
    outcome.assert_refusal(err, "failed", "check")
    assert "syntax error" in (err.data.get("detail") or ""), err.data
    nft.heal()
    assert core_as("agent").call("fw.acct_get") == before


def test_a_table_that_cannot_be_read_is_failed_not_none(core_system, core_as, nft):
    _put(core_as)
    nft.fail("list")
    assert core_as("agent").refused("fw.acct_get").name == "failed"


def test_garbage_from_nft_is_failed_not_none(core_system, core_as):
    core_system.program("nft", has=["list"], out="not json\n")
    assert core_as("agent").refused("fw.acct_get").name == "failed"


def test_without_nft_accounting_is_unavailable(core_system, core_as):
    outcome.assert_refusal(core_as("agent").refused("fw.acct_get"), "unavailable", "program", program="nft")


# ── пустые подсети и счётчик ↓ без пары ──────────────────────────────────────
def test_without_subnets_the_same_composition_touches_nothing(core_system, core_as, nft):
    """Без подсетей пользователей статика ставится без правил — и сверка ждёт ноль правил, а не
    полный набор: иначе таблица переписывалась бы каждым вызовом."""
    agent = core_as("agent")
    assert agent.call("fw.acct_put", links=LINKS, subnets=(), devices=(D1,)) is True
    assert agent.call("fw.acct_get").rules == 0
    before = nft.changes()
    assert agent.call("fw.acct_put", links=LINKS, subnets=(), devices=(D1,)) is False
    assert nft.changes() == before, "та же таблица без подсетей переписана"


def test_a_device_down_counter_without_its_up_pair_is_taken_away(core_system, core_as, nft):
    _put(core_as, (D1,))
    nft.load(f"add counter {ACCT} d7_dn\n")
    assert "d7_dn" in core_as("agent").call("fw.acct_get").counters
    assert _put(core_as, (D1,)) is True
    got = core_as("agent").call("fw.acct_get")
    assert "d7_dn" not in got.counters, got.counters
    assert {"d1_up", "d1_dn"} <= set(got.counters), got.counters


@pytest.mark.parametrize("step", ["check", "load"])
def test_a_refused_step_names_itself_the_program_and_its_errors(core_system, core_as, nft, step):
    nft.fail(step, err="Error: Could not process rule: No such file or directory\n")
    err = core_as("agent").refused("fw.acct_put", links=LINKS, subnets=SUBS, devices=(D1,))
    outcome.assert_refusal(err, "failed", step, program="nft", code=1)
    assert "Could not process rule" in err.data["detail"], err.data
