"""`route.provision` копит предупреждения всех прошедших шагов и отдаёт их и при отказе позднего шага; слово сноса
системной службы dnsmasq (`DNS_TAKEOVER=1`) получает только шаг обвязки, не закрепление и не файл окружения юнита.

Цена ошибки: строку «системная служба выключена» шага обвязки стирал исход закрепления или линка — администратор не
узнавал, что чужая служба на хосте выключена; слово в окружении юнита — снос на каждой загрузке, где строку о нём
никто не увидит.
"""
from __future__ import annotations

import pytest

from awgbot.core.route.model import PROVISION_S, HostParams

from tests5.core.route import _make
from tests5.core.route._make import HOST_SCRIPT, LINK_SCRIPT
from tests5.kit.core import outcome

PARAMS = HostParams(subnet="10.8.1.0/24", dns1="10.8.1.1", dns2=None, admin_dns="10.255.53.53", iface="awg0")
ENV_FILE = "/etc/awg-bot/core/routing.env"
OFF = "[resolver:ВНИМАНИЕ[dnsmasq_disabled]] слова для человека\n"


@pytest.fixture()
def scripts(core_system):
    core_system.dir("/etc/awg-bot/core")
    core_system.script(HOST_SCRIPT)
    core_system.script(LINK_SCRIPT)
    core_system.program(HOST_SCRIPT, out="обвязка хоста: готово\n", install=False)
    core_system.program(HOST_SCRIPT, args=["--apply"], out="готово\n", err=OFF, install=False)
    core_system.program(LINK_SCRIPT, out="link: awglink up\n", install=False)
    core_system.program("dpkg-query", out="ii ")
    return core_system


def _run(core_as):
    agent = core_as("agent")
    agent.call("route.host_put", params=PARAMS)
    job = agent.call("route.provision", keepalive="20-40").job
    _make.finish(agent, job, "routeprov", PROVISION_S)
    return agent.call("route.provision_result", job=job)


def test_the_warning_of_the_host_step_outlives_the_later_steps(core_system, core_as, scripts):
    got = _run(core_as)
    outcome.assert_ran(got.ran, "ok", how="done", warns=("dnsmasq_disabled",))
    assert got.warns == ("dnsmasq_disabled",), got


def test_the_warning_of_the_host_step_comes_with_a_failed_later_step(core_system, core_as, scripts):
    core_system.program(LINK_SCRIPT, args=["--apply"], code=1, err="ОШИБКА[link_down]: слова\n", install=False)
    got = _run(core_as)
    assert got.step == "link", got
    outcome.assert_ran(got.ran, "refused", why="link_down")
    assert got.warns == ("dnsmasq_disabled",), got


def test_only_the_host_step_gets_the_word_and_the_unit_environment_never_does(core_system, core_as, scripts):
    _run(core_as)
    env = {tuple(c.args): dict(c.env) for c in core_system.calls(HOST_SCRIPT)}
    assert env[("--apply",)].get("DNS_TAKEOVER") == "1", env
    assert "DNS_TAKEOVER" not in env[("--install-unit",)], env
    (link,) = [dict(c.env) for c in core_system.calls(LINK_SCRIPT)]
    assert "DNS_TAKEOVER" not in link, link
    assert b"DNS_TAKEOVER" not in core_system.read(ENV_FILE), "слово сноса в файле окружения юнита"
