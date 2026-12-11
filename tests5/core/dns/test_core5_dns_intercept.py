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

from awgbot.core.route.model import HostParams

from tests5.core.dns._make import DEPLOYED_UNIT, INTERCEPT, INTERCEPT_SCRIPT
from tests5.core.fw._nft import Nft
from tests5.kit.core import outcome
from tests5.kit.core.system import SCRIPTS

TABLE = f"table {INTERCEPT} {{\n chain dns_intercept {{\n type nat hook prerouting priority -100; policy accept;\n }}\n}}\n"


@pytest.fixture()
def nft(core_system):
    return Nft(core_system)


PARAMS = HostParams(subnet="10.8.1.0/24", dns1="10.8.1.1", dns2=None, admin_dns="10.255.53.53", iface="awg0")


def _deployed(system, core_as):
    """Обвязка закреплена, значения обвязки приняты."""
    system.file(DEPLOYED_UNIT, "[Unit]\nDescription=awg-bot routing\n")
    system.script(INTERCEPT_SCRIPT)
    system.dir("/etc/awg-bot/core")                 # каталог настроек службы хоста кладёт установка
    core_as("agent").call("route.host_put", params=PARAMS)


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
    _deployed(core_system, core_as)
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
    _deployed(core_system, core_as)
    core_system.program(INTERCEPT_SCRIPT, err=f"ОШИБКА[{why}]: слова для человека\n", code=code, install=False)
    outcome.assert_ran(core_as("agent").call("dns.intercept_apply"), "refused", why=why)


def test_on_a_host_where_the_binding_is_not_pinned_nothing_runs(core_system, core_as, nft):
    core_system.script(INTERCEPT_SCRIPT)
    outcome.assert_refusal(core_as("agent").refused("dns.intercept_apply"), "unavailable", "not_deployed")
    assert core_system.calls(INTERCEPT_SCRIPT) == [] and nft.changes() == 0


def test_without_the_scripts_directory_it_is_unavailable(core_system, core_as, nft):
    core_system.file(DEPLOYED_UNIT, "[Unit]\n")
    core_system.dir("/etc/awg-bot/core")
    core_as("agent").call("route.host_put", params=PARAMS)
    core_system.remove(SCRIPTS)
    outcome.assert_refusal(core_as("agent").refused("dns.intercept_apply"), "unavailable", "scripts")


def test_apply_is_not_the_terminal_s(core_system, core_as, nft):
    outcome.assert_refusal(core_as("cli").refused("dns.intercept_apply"), "denied", "class")


def test_the_tick_puts_the_table_back_where_the_binding_is_pinned_and_leaves_it_when_it_stands(core_system, core_as,
                                                                                                core_tick, nft):
    """Таблица перехвата в ядре между загрузками не живёт: такт ставит её генератором, когда
    обвязка закреплена, а таблицы нет; стоит — генератор не запускается."""
    _deployed(core_system, core_as)
    core_system.program(INTERCEPT_SCRIPT, out="готово\n", install=False)
    core_as("agent").call("dns.intercept_present")
    before = len(core_system.calls(INTERCEPT_SCRIPT))
    core_tick()
    assert len(core_system.calls(INTERCEPT_SCRIPT)) == before + 1, "такт не поставил недостающую таблицу"
    nft.load(TABLE)
    core_tick()
    assert len(core_system.calls(INTERCEPT_SCRIPT)) == before + 1, "генератор запущен при стоящей таблице"


def test_without_accepted_values_the_generator_does_not_run(core_system, core_as, core_tick, nft):
    """Своих умолчаний у генератора нет: значений не принимали — отказ, такт таблицу не ставит."""
    core_system.file(DEPLOYED_UNIT, "[Unit]\n")
    core_system.script(INTERCEPT_SCRIPT)
    outcome.assert_refusal(core_as("agent").refused("dns.intercept_apply"), "unavailable", "params")
    core_tick()
    assert core_system.calls(INTERCEPT_SCRIPT) == []


def test_the_generator_gets_the_accepted_values(core_system, core_as, nft):
    _deployed(core_system, core_as)
    core_system.program(INTERCEPT_SCRIPT, out="готово\n", install=False)
    core_as("agent").call("dns.intercept_apply")
    env = dict(core_system.calls(INTERCEPT_SCRIPT)[-1].env)
    assert (env.get("CLIENT_SUBNET"), env.get("CLIENT_DNS_ADDR"), env.get("ADMIN_DNS"), env.get("AWG_IF")) == \
        ("10.8.1.0/24", "10.8.1.1", "10.255.53.53", "awg0"), env


def test_a_failed_table_for_new_values_is_set_by_the_next_tick_although_one_stands(core_system, core_as, core_tick, nft):
    """Новые значения, а таблица по ним не встала: стоящая прежняя таблица такт не останавливает."""
    _deployed(core_system, core_as)
    nft.load(TABLE)
    core_system.program(INTERCEPT_SCRIPT, code=1, install=False)
    core_as("agent").call("route.host_put", params=HostParams(subnet="10.9.1.0/24", dns1="10.9.1.1", dns2=None,
                                                               admin_dns="10.255.53.53", iface="awg0"))
    core_system.program(INTERCEPT_SCRIPT, out="готово\n", install=False)
    before = len(core_system.calls(INTERCEPT_SCRIPT))
    core_tick()
    calls = core_system.calls(INTERCEPT_SCRIPT)
    assert len(calls) == before + 1, "такт не поставил таблицу по новым значениям"
    assert dict(calls[-1].env).get("CLIENT_SUBNET") == "10.9.1.0/24"
    core_tick()
    assert len(core_system.calls(INTERCEPT_SCRIPT)) == before + 1, "встала — генератор запущен снова"


def test_a_restarted_host_service_sets_the_table_once_although_one_stands(core_system, core_env, core_as, nft):
    """С какими значениями встала стоящая таблица, новый процесс не знает: где обвязка закреплена,
    старт ставит её заново один раз."""
    from tests5.core.route import _make as route_make
    _deployed(core_system, core_as)
    core_system.program(INTERCEPT_SCRIPT, out="готово\n", install=False)
    nft.load(TABLE)
    before = len(core_system.calls(INTERCEPT_SCRIPT))
    lazy, again = route_make.restarted(core_env)
    try:
        again.call("dns.intercept_present")
    finally:
        lazy.close()
    assert len(core_system.calls(INTERCEPT_SCRIPT)) == before + 1


def test_without_nft_the_tick_says_it_once_until_the_program_is_back(core_system, core_as, core_tick, caplog):
    """Без программы nft такт ни проверить, ни поставить таблицу не может: одна строка до появления программы, такт
    не падает; программа вернулась — такт ставит таблицу как прежде; пропала снова — снова одна строка."""
    import logging

    def said():
        return [r for r in caplog.records if r.levelno >= logging.WARNING]

    with caplog.at_level(logging.WARNING):
        _deployed(core_system, core_as)
        core_system.program(INTERCEPT_SCRIPT, out="готово\n", install=False)
        before = len(core_system.calls(INTERCEPT_SCRIPT))
        for _ in range(3):
            core_tick()
        first = said()
        assert len(first) == 1 and first[0].name == "awgbot.core" and first[0].exc_info is None, first
        assert len(core_system.calls(INTERCEPT_SCRIPT)) == before, "генератор запущен без программы nft"
        Nft(core_system)
        core_tick()
        assert len(core_system.calls(INTERCEPT_SCRIPT)) == before + 1, "программа вернулась — таблица не поставлена"
        assert len(said()) == 1
        core_system.uninstall("nft")
        core_tick()
        core_tick()
        assert len(said()) == 2, said()


LIST_REFUSED = "Error: Could not process rule: Operation not permitted\n"


def test_an_unreadable_kernel_does_not_stop_the_table_that_did_not_stand_for_new_values(core_system, core_as,
                                                                                       core_tick, nft):
    """Таблица по новым значениям не встала: стоит ли прежняя — не в счёт, отказ её чтения такт не останавливает."""
    _deployed(core_system, core_as)
    core_system.program(INTERCEPT_SCRIPT, code=1, install=False)
    core_as("agent").call("route.host_put", params=HostParams(subnet="10.9.1.0/24", dns1="10.9.1.1", dns2=None,
                                                               admin_dns="10.255.53.53", iface="awg0"))
    core_system.program(INTERCEPT_SCRIPT, out="готово\n", install=False)
    nft.fail("list", code=2, err=LIST_REFUSED)
    before = len(core_system.calls(INTERCEPT_SCRIPT))
    core_tick()
    assert len(core_system.calls(INTERCEPT_SCRIPT)) == before + 1, "отказ чтения остановил постановку по новым значениям"


def test_an_unreadable_kernel_is_not_taken_for_a_missing_table(core_system, core_as, core_tick, nft):
    """Таблица стоит по принятым значениям: отказ её чтения — не «таблицы нет», генератор не идёт."""
    _deployed(core_system, core_as)
    core_system.program(INTERCEPT_SCRIPT, out="готово\n", install=False)
    nft.load(TABLE)
    core_tick()
    nft.fail("list", code=2, err=LIST_REFUSED)
    before = len(core_system.calls(INTERCEPT_SCRIPT))
    core_tick()
    assert len(core_system.calls(INTERCEPT_SCRIPT)) == before


def test_missing_values_are_said_once_not_every_tick(core_system, core_as, core_tick, nft, caplog):
    import logging
    core_system.file(DEPLOYED_UNIT, "[Unit]\n")
    core_system.script(INTERCEPT_SCRIPT)
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        core_tick()
        first = len([r for r in caplog.records if r.levelno == logging.WARNING])
        core_tick()
        core_tick()
        assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == first >= 1
