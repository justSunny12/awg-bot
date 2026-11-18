"""`dns.intercept_present`, `dns.intercept_apply` — таблица перехвата DNS пользователей и отказа
DoT: чтение (агенту и терминалу) и постановка генератором обвязки по текущим настройкам.

Цена ошибки: «не прочитать», отданное как «таблицы нет», — агент ставит её заново на каждом
такте и молчит об отказе nft; постановка на хосте, где обвязка не закреплена (откатили), —
таблица перехвата заворачивает DNS пользователей на резолвер, которого нет, и у всех нет
интернета; отказ генератора, прочитанный успехом, — после смены адреса резолвера DNS
пользователей уходит на прежний адрес.
"""
from __future__ import annotations

import pytest

from tests5.core.dns._make import DEPLOYED_UNIT, INTERCEPT, INTERCEPT_SCRIPT
from tests5.core.fw._nft import Nft
from tests5.kit.core import outcome
from tests5.kit.core.system import SCRIPTS

TABLE = f"table {INTERCEPT} {{\n chain dns_intercept {{\n type nat hook prerouting priority -100; policy accept;\n }}\n}}\n"


@pytest.fixture()
def nft(core_system):
    return Nft(core_system)


def _deployed(system):
    system.file(DEPLOYED_UNIT, "[Unit]\nDescription=awg-bot routing\n")
    system.script(INTERCEPT_SCRIPT)


@pytest.mark.parametrize("cls", ["agent", "cli"])
def test_present_follows_the_kernel(core_system, core_as, nft, cls):
    assert core_as(cls).call("dns.intercept_present") is False
    nft.load(TABLE)
    assert core_as(cls).call("dns.intercept_present") is True


def test_a_kernel_that_cannot_be_read_is_failed_not_absent(core_system, core_as, nft):
    nft.fail("list", code=2, err="Error: Could not process rule: Operation not permitted\n")
    assert core_as("agent").refused("dns.intercept_present").name == "failed"


def test_without_nft_presence_is_unavailable(core_system, core_as):
    outcome.assert_refusal(core_as("agent").refused("dns.intercept_present"), "unavailable", "program", program="nft")


def test_apply_runs_the_generator_and_answers_its_outcome(core_system, core_as, nft):
    _deployed(core_system)
    core_system.program(INTERCEPT_SCRIPT, out="── Перехват DNS пользователей и отказ DoT (таблица nftables)\n",
                        install=False)
    agent = core_as("agent")
    agent.call("dns.intercept_present")         # служба хоста поднята: шаг старта сам ставит недостающую таблицу
    before = len(core_system.calls(INTERCEPT_SCRIPT))
    ran = agent.call("dns.intercept_apply")
    outcome.assert_ran(ran, "ok", how="done")
    assert len(core_system.calls(INTERCEPT_SCRIPT)) == before + 1


@pytest.mark.parametrize("why, code", [("nft_rejected", 1), ("locked", 1), ("arg_shape", 2)])
def test_a_refusal_of_the_generator_is_an_outcome_with_its_code(core_system, core_as, nft, why, code):
    _deployed(core_system)
    core_system.program(INTERCEPT_SCRIPT, err=f"ОШИБКА[{why}]: слова для человека\n", code=code, install=False)
    outcome.assert_ran(core_as("agent").call("dns.intercept_apply"), "refused", why=why)


def test_on_a_host_where_the_binding_is_not_pinned_nothing_runs(core_system, core_as, nft):
    core_system.script(INTERCEPT_SCRIPT)
    outcome.assert_refusal(core_as("agent").refused("dns.intercept_apply"), "unavailable", "not_deployed")
    assert core_system.calls(INTERCEPT_SCRIPT) == [] and nft.changes() == 0


def test_without_the_scripts_directory_it_is_unavailable(core_system, core_as, nft):
    core_system.file(DEPLOYED_UNIT, "[Unit]\n")
    core_system.remove(SCRIPTS)
    outcome.assert_refusal(core_as("agent").refused("dns.intercept_apply"), "unavailable", "scripts")


def test_apply_is_not_the_terminal_s(core_system, core_as, nft):
    outcome.assert_refusal(core_as("cli").refused("dns.intercept_apply"), "denied", "class")


def test_the_tick_puts_the_table_back_where_the_binding_is_pinned_and_leaves_it_when_it_stands(core_system, core_as,
                                                                                                core_tick, nft):
    """Таблица перехвата в ядре между загрузками не живёт: такт ставит её генератором, когда
    обвязка закреплена, а таблицы нет; стоит — генератор не запускается."""
    _deployed(core_system)
    core_system.program(INTERCEPT_SCRIPT, out="готово\n", install=False)
    core_as("agent").call("dns.intercept_present")
    before = len(core_system.calls(INTERCEPT_SCRIPT))
    core_tick()
    assert len(core_system.calls(INTERCEPT_SCRIPT)) == before + 1, "такт не поставил недостающую таблицу"
    nft.load(TABLE)
    core_tick()
    assert len(core_system.calls(INTERCEPT_SCRIPT)) == before + 1, "генератор запущен при стоящей таблице"
