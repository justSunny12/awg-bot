"""`route.provision`, `route.provision_result` — развёртывание обвязки условной маршрутизации
заданием `routeprov`: юнит резолвера (нет — пакет), обвязка хоста, закрепление, линк — подряд,
отказавший шаг останавливает остальные.

Цена ошибки: шаг после отказавшего — линк поднят над необвязанным хостом, транзит уходит в
никуда; два развёртывания разом — перемешанные файлы обвязки; исход, где шаг назван не тот, —
бот советует чинить пакет, когда отказал скрипт; «задание идёт», прочитанное как исход, —
агент считает развёртывание сделанным.
"""
from __future__ import annotations

import pytest

from awgbot.core.job.model import JOB_ID
from awgbot.core.route.model import PROVISION_S

from tests5.core.route import _make
from tests5.core.route._make import HOST_SCRIPT, LINK_SCRIPT
from tests5.kit.core import outcome
from tests5.kit.core.system import SCRIPTS

UNITS_WITH = "UNIT FILE STATE PRESET\ndnsmasq.service enabled enabled\n\n1 unit files listed.\n"
UNITS_WITHOUT = "UNIT FILE STATE PRESET\n\n0 unit files listed.\n"


@pytest.fixture()
def scripts(core_system):
    core_system.script(HOST_SCRIPT)
    core_system.script(LINK_SCRIPT)
    core_system.program(HOST_SCRIPT, out="обвязка хоста: готово\n", install=False)
    core_system.program(LINK_SCRIPT, out="link: awglink up\n", install=False)
    core_system.program("systemctl", out=UNITS_WITH, has=["list-unit-files"])
    core_system.program("apt-get", out="Setting up dnsmasq (2.90-4) ...\n")
    return core_system


def _steps(system):
    out = []
    for c in system.calls():
        if c.prog == "apt-get" and "install" in c.args:
            out.append("apt")
        elif c.prog == HOST_SCRIPT:
            out.append("host:" + " ".join(c.args))
        elif c.prog == LINK_SCRIPT:
            out.append("link:" + " ".join(c.args))
    return out


def _run(core_as):
    agent = core_as("agent")
    job = agent.call("route.provision").job
    assert len(job) == JOB_ID
    ran = _make.finish(agent, job, "routeprov", PROVISION_S)
    return agent, job, ran


def test_all_steps_run_in_order_and_the_result_names_none(core_system, core_as, scripts):
    agent, job, ran = _run(core_as)
    outcome.assert_ran(ran, "ok", how="done")
    got = agent.call("route.provision_result", job=job)
    assert got.step is None, got
    outcome.assert_ran(got.ran, "ok", how="done")
    assert _steps(core_system) == ["host:--apply", "host:--install-unit", "link:--apply"], _steps(core_system)


def test_without_the_resolver_unit_the_package_goes_first(core_system, core_as, scripts):
    core_system.program("systemctl", out=UNITS_WITHOUT, has=["list-unit-files"])
    _agent, _job, ran = _run(core_as)
    outcome.assert_ran(ran, "ok")
    assert _steps(core_system)[0] == "apt", _steps(core_system)
    assert any("dnsmasq" in c.args for c in core_system.calls("apt-get"))


def test_a_failed_package_stops_everything_and_is_named(core_system, core_as, scripts):
    core_system.program("systemctl", out=UNITS_WITHOUT, has=["list-unit-files"])
    core_system.program("apt-get", code=100, err="E: Unable to locate package dnsmasq\n")
    agent, job, ran = _run(core_as)
    got = agent.call("route.provision_result", job=job)
    assert got.step == "apt", got
    outcome.assert_ran(got.ran, "refused", why="pkg_install")
    assert _steps(core_system) == ["apt"], "шаги после отказавшего пакета запускались"


@pytest.mark.parametrize("step, prog, args, why", [
    ("host", HOST_SCRIPT, ["--apply"], "nft_rejected"),
    ("pin", HOST_SCRIPT, ["--install-unit"], "write"),
    ("link", LINK_SCRIPT, ["--apply"], "link_down"),
])
def test_a_failed_step_stops_the_rest_and_carries_its_code(core_system, core_as, scripts, step, prog, args, why):
    core_system.program(prog, args=args, code=1, err=f"ОШИБКА[{why}]: слова для человека\n", install=False)
    agent, job, ran = _run(core_as)
    got = agent.call("route.provision_result", job=job)
    assert got.step == step, got
    outcome.assert_ran(got.ran, "refused", why=why)
    order = ["host:--apply", "host:--install-unit", "link:--apply"]
    assert _steps(core_system) == order[:order.index(f"{'link' if prog == LINK_SCRIPT else 'host'}:{args[0]}") + 1]


def test_a_second_provision_while_one_runs_is_busy_job(core_system, core_as, scripts):
    core_system.program(HOST_SCRIPT, args=["--apply"], gate="hold", out="ok\n", install=False)
    agent = core_as("agent")
    job = agent.call("route.provision").job
    core_system.wait_started(HOST_SCRIPT)
    try:
        outcome.assert_refusal(agent.refused("route.provision"), "busy", "job")
        outcome.assert_refusal(agent.refused("route.provision_result", job=job), "invalid", "unknown")
    finally:
        core_system.open_gate("hold")
    _make.finish(agent, job, "routeprov", PROVISION_S)


def test_an_unknown_job_has_no_result(core_system, core_as, scripts):
    err = core_as("agent").refused("route.provision_result", job="0" * JOB_ID)
    outcome.assert_refusal(err, "invalid", "unknown")
    assert str(err.data.get("path", "")).rsplit(".", 1)[-1] == "job", err


def test_without_the_scripts_directory_it_is_unavailable(core_system, core_as):
    core_system.remove(SCRIPTS)
    outcome.assert_refusal(core_as("agent").refused("route.provision"), "unavailable", "scripts")
