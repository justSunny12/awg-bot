"""Резолвер пользователей — свой экземпляр: скрипт получает свой каталог, состояние читается из
своего конфига и своего юнита, дополнять на старте нечего.

Цена ошибки: скрипт, названный каталогом системного dnsmasq, пишет в чужую службу; состояние,
спрошенное у `dnsmasq.service`, — агент тревожит или молчит по чужой службе, а не по своей.
"""
from __future__ import annotations

from awgbot.core.dns.model import USERS_DNS_S

from tests5.core.dns._make import USERS_CONF, USERS_SCRIPT, service
from tests5.core.route._make import finish
from tests5.kit.core import outcome

ADDR = "10.8.1.1"


def test_the_users_script_is_given_its_own_directory(core_system, core_as):
    core_system.script(USERS_SCRIPT)
    core_system.program(USERS_SCRIPT, out="готово\n", install=False)
    agent = core_as("agent")
    job = agent.call("dns.users_install", addr=ADDR).job
    outcome.assert_ran(finish(agent, job, "usersdns", USERS_DNS_S), "ok", how="installed")
    [call] = core_system.calls(USERS_SCRIPT)
    assert dict(call.env).get("RESOLVER_DIR") == "/etc/awgbot-dns", dict(call.env)
    assert USERS_CONF.startswith("/etc/awgbot-dns/conf.d/")


def test_the_users_state_asks_the_own_unit(core_system, core_as):
    core_system.file(USERS_CONF, f"listen-address={ADDR}\n")
    service(core_system, "active")
    assert core_as("agent").call("dns.users_state").active is True
    asked = [list(c.args) for c in core_system.calls("systemctl")]
    assert asked and all("awgbot-dns.service" in a for a in asked), asked


def test_there_is_no_operation_that_patches_the_unit():
    """Юнит свой и целиком из поставки — операции дополнения нет ни в договоре, ни у роли."""
    from awgbot.core.dns.api import SERVED, Api
    assert not hasattr(Api, "users_dropin")
    assert all("users_dropin" not in ops for ops in SERVED.values())


def test_an_instance_kept_only_for_the_intercept_is_not_the_resolver_of_users(core_system, core_as):
    """Скрипт резолвера под одним перехватом транзита заводит главный файл, юнит и файл перехвата, а файла резолвера
    пользователей — нет: резолвер пользователей «не установлен», и переезд не ставит его на адрес окна."""
    core_system.file("/etc/awgbot-dns/dnsmasq.conf", "bind-interfaces\n")
    core_system.file("/etc/awgbot-dns/conf.d/awgbot-intercept.conf", "listen-address=10.255.53.1\nno-resolv\n")
    service(core_system, "active")
    got = core_as("agent").call("dns.users_state")
    assert got.installed is False and got.listen == (), got
