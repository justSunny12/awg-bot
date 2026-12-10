"""Резолвер пользователей (`users_state`, `users_install`, `users_listen_add`,
`users_listen_drop` — заданием `usersdns`) и резолвер администратора
(`admin_state`, `admin_ensure` — скриптом поставки) на сервере.

Цена ошибки: «конфиг не прочитать», отданное как «не установлен», — агент ставит резолвер
поверх живого и перезапускает DNS всех пользователей; отказ скрипта, прочитанный успехом, —
агент считает, что резолвер слушает новый адрес, и выдаёт его в конфигах; снятие последнего
адреса — пользователи без DNS; два задания резолвера разом — перемешанные конфиги dnsmasq;
два прогона скрипта администратора разом — полузаписанный экземпляр.
"""
from __future__ import annotations

import logging
import threading

import pytest

from awgbot.core.dns.model import USERS_DNS_S, AdminDns, UsersDns

from tests5.core.dns._make import ADMIN_CONF, ADMIN_SCRIPT, USERS_CONF, USERS_SCRIPT, service
from tests5.core.route._make import finish
from tests5.kit.core import outcome
from tests5.kit.core.client import CoreCaller
from tests5.kit.core.system import SCRIPTS

ADDR, ADDR2 = "10.8.1.1", "10.8.2.1"


# ── резолвер пользователей: состояние ────────────────────────────────────────
def test_users_state_reads_the_config_and_the_service(core_system, core_as):
    core_system.file(USERS_CONF, f"# awgbot-resolver.conf\nlisten-address={ADDR}\nlisten-address={ADDR2}\n")
    service(core_system, "active")
    got = core_as("agent").call("dns.users_state")
    assert got == UsersDns(True, (ADDR, ADDR2), True), got


def test_users_state_without_the_config_is_not_installed(core_system, core_as):
    service(core_system, "inactive")
    got = core_as("agent").call("dns.users_state")
    assert (got.installed, got.listen, got.active) == (False, (), False), got


def test_users_state_with_a_silent_systemd_says_none(core_system, core_as):
    core_system.file(USERS_CONF, f"listen-address={ADDR}\n")
    service(core_system, None)
    assert core_as("agent").call("dns.users_state").active is None


def test_an_unreadable_users_config_is_failed_read_not_not_installed(core_system, core_as):
    core_system.unreadable(USERS_CONF)
    core_system.program("systemctl", out="active\n")
    outcome.assert_refusal(core_as("agent").refused("dns.users_state"), "failed", "read")


# ── резолвер пользователей: задания ──────────────────────────────────────────
@pytest.fixture()
def users(core_system):
    core_system.script(USERS_SCRIPT)
    core_system.program(USERS_SCRIPT, out="готово\n", install=False)
    core_system.program("systemctl", out="active\n")
    return core_system


@pytest.mark.parametrize("op, args, how", [
    ("dns.users_install", {"addr": ADDR}, "installed"), ("dns.users_listen_add", {"addr": ADDR2}, "added"),
    ("dns.users_listen_drop", {"addr": ADDR2}, "removed"),
])
def test_each_users_action_is_a_job_with_its_variant(core_system, core_as, users, op, args, how):
    agent = core_as("agent")
    job = agent.call(op, **args).job
    outcome.assert_ran(finish(agent, job, "usersdns", USERS_DNS_S), "ok", how=how)
    [call] = core_system.calls(USERS_SCRIPT)
    if "addr" in args:
        assert args["addr"] in call.args, call.args


@pytest.mark.parametrize("why", ["pkg_install", "dnsmasq_test", "port_taken", "dnsmasq_host_dns", "dnsmasq_down",
                                 "no_addrs", "last_addr"])
def test_a_refusal_of_the_users_script_is_the_job_outcome_with_its_code(core_system, core_as, users, why):
    core_system.program(USERS_SCRIPT, err=f"ОШИБКА[{why}]: слова для человека\n", code=1, install=False)
    agent = core_as("agent")
    job = agent.call("dns.users_listen_drop" if why == "last_addr" else "dns.users_install", addr=ADDR).job
    outcome.assert_ran(finish(agent, job, "usersdns", USERS_DNS_S), "refused", why=why)


@pytest.mark.parametrize("op, args", [("dns.users_install", {"addr": ADDR}), ("dns.users_listen_drop", {"addr": ADDR2})])
def test_the_system_dnsmasq_disabled_by_the_script_is_a_warning_of_the_job_and_a_journal_line(
        core_system, core_as, users, caplog, op, args):
    """Скрипт выключил чужую службу на хосте: агент узнаёт об этом предупреждением исхода (уведомление
    администратору — его дело), журнал службы хоста — своей строкой."""
    core_system.program(USERS_SCRIPT, out="готово\n", install=False,
                        err="[resolver:ВНИМАНИЕ[dnsmasq_disabled]] слова для человека\n")
    agent = core_as("agent")
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        job = agent.call(op, **args).job
        outcome.assert_ran(finish(agent, job, "usersdns", USERS_DNS_S), "ok", warns=("dnsmasq_disabled",))
    assert [r for r in caplog.records if "dnsmasq" in r.getMessage() and r.levelno == logging.WARNING], \
        "выключение чужой службы без строки журнала службы хоста"


def test_a_second_users_job_while_one_runs_is_busy_job(core_system, core_as, users):
    core_system.program(USERS_SCRIPT, gate="hold", out="готово\n", install=False)
    agent = core_as("agent")
    job = agent.call("dns.users_install", addr=ADDR).job
    core_system.wait_started(USERS_SCRIPT)
    try:
        outcome.assert_refusal(agent.refused("dns.users_listen_add", addr=ADDR2), "busy", "job")
    finally:
        core_system.open_gate("hold")
    finish(agent, job, "usersdns", USERS_DNS_S)
    assert len(core_system.calls(USERS_SCRIPT)) == 1


def test_users_actions_without_the_scripts_directory_are_unavailable(core_system, core_as):
    core_system.remove(SCRIPTS)
    outcome.assert_refusal(core_as("agent").refused("dns.users_install", addr=ADDR), "unavailable", "scripts")


@pytest.mark.parametrize("bad", ["10.8.1.300", "2001:db8::1", "10.8.1.1/24", "-x"])
def test_an_address_out_of_shape_never_reaches_the_script(core_system, core_as, users, bad):
    assert core_as("agent").refused("dns.users_install", addr=bad).name == "invalid"
    assert core_system.calls(USERS_SCRIPT) == []


# ── резолвер администратора ──────────────────────────────────────────────────
def test_admin_state_reads_the_instance_its_upstream_and_service(core_system, core_as):
    core_system.file(ADMIN_CONF, "listen-address=10.255.53.53\nserver=10.8.1.1\n")
    service(core_system, "active")
    assert core_as("agent").call("dns.admin_state") == AdminDns(True, "10.8.1.1", True)


def test_admin_state_without_the_instance_is_not_installed(core_system, core_as):
    service(core_system, "inactive")
    got = core_as("agent").call("dns.admin_state")
    assert (got.installed, got.upstream) == (False, None), got


def test_an_unreadable_admin_config_is_failed_read(core_system, core_as):
    core_system.unreadable(ADMIN_CONF)
    core_system.program("systemctl", out="active\n")
    outcome.assert_refusal(core_as("agent").refused("dns.admin_state"), "failed", "read")


@pytest.fixture()
def admin(core_system):
    core_system.script(ADMIN_SCRIPT)
    core_system.program(ADMIN_SCRIPT, out="резолвер админа слушает 10.255.53.53, остальное — к 10.8.1.1\n",
                        install=False)
    return core_system


def test_admin_ensure_runs_the_script_with_both_addresses(core_system, core_as, admin):
    ran = core_as("agent").call("dns.admin_ensure", upstream="10.8.1.1", addr="10.255.53.53")
    outcome.assert_ran(ran, "ok", how="done")
    [call] = core_system.calls(ADMIN_SCRIPT)
    assert "10.8.1.1" in call.args, call.args
    assert "10.255.53.53" in call.args or call.env.get("ADMIN_ADDR") == "10.255.53.53", (call.args, call.env)


@pytest.mark.parametrize("why", ["locked", "no_dnsmasq", "dnsmasq_test", "dnsmasq_down"])
def test_a_refusal_of_the_admin_script_is_an_outcome_with_its_code(core_system, core_as, admin, why):
    core_system.program(ADMIN_SCRIPT, err=f"ОШИБКА[{why}]: слова для человека\n", code=1, install=False)
    outcome.assert_ran(core_as("agent").call("dns.admin_ensure", upstream="10.8.1.1", addr="10.255.53.53"),
                       "refused", why=why)


def test_a_second_admin_ensure_while_one_runs_is_busy_lock(core_system, core_as, core_dispatcher, admin):
    core_system.program(ADMIN_SCRIPT, gate="hold", out="ok\n", install=False)
    agent = core_as("agent")
    box = {}

    def first():
        box["ran"] = agent.call("dns.admin_ensure", upstream="10.8.1.1", addr="10.255.53.53")
    t = threading.Thread(target=first, daemon=True)
    t.start()
    core_system.wait_started(ADMIN_SCRIPT)
    try:
        other = CoreCaller(core_dispatcher, "agent")
        outcome.assert_refusal(other.refused("dns.admin_ensure", upstream="10.8.1.1", addr="10.255.53.53"), "busy",
                               "lock")
    finally:
        core_system.open_gate("hold")
        t.join(30)
    outcome.assert_ran(box["ran"], "ok")
    assert len(core_system.calls(ADMIN_SCRIPT)) == 1


def test_admin_ensure_without_the_scripts_directory_is_unavailable(core_system, core_as):
    core_system.remove(SCRIPTS)
    outcome.assert_refusal(core_as("agent").refused("dns.admin_ensure", upstream="10.8.1.1", addr="10.255.53.53"),
                           "unavailable", "scripts")
