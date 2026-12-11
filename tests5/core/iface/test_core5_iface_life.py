"""`iface`: жизнь интерфейса сервера — `define` (задание `ifdefine`), `define_result`, `retire`.

Цена ошибки: второе задание поверх идущего — два скрипта пишут один конфиг, интерфейс под
переезд встаёт с чужими ключами; «конфиг уже был», принятый за созданный, — агент считает
свежим интерфейс с живыми пирами и перезаписывает их; `retire`, бросивший второй шаг после
отказа первого, — интерфейс снова встаёт при загрузке; отказ, названный не первым случившимся,
— администратор чинит не то.
"""
from __future__ import annotations

import pytest

from awgbot.core.iface.model import DEFINE_S
from awgbot.core.job.model import JOB_ID, WAIT_MAX

from tests5.core.iface import _make as mk
from tests5.kit.core import outcome


def _finish(agent, job):
    for _ in range(DEFINE_S // WAIT_MAX + 2):
        got = agent.call("job.wait", id=job, seconds=WAIT_MAX)
        if got.ran is not None:
            assert got.kind == "ifdefine" and got.id == job, got
            return got.ran
    raise AssertionError(f"задание {job} не кончилось за {DEFINE_S} с")


def _define(core_as, iface="awg1", prefix="10.8.2", port=41000):
    agent = core_as("agent")
    started = agent.call("iface.define", iface=iface, subnet_prefix=prefix, listen_port=port)
    assert len(started.job) == JOB_ID, started
    return agent, started.job


# ── define, define_result ────────────────────────────────────────────────────
def test_define_creates_the_interface_and_takes_its_model_from_the_new_config(core_system, core_as):
    k = mk.server(core_system)
    mk.install_server_init(core_system)
    agent, job = _define(core_as)
    outcome.assert_ran(_finish(agent, job), "ok", how="created")
    got = agent.call("iface.define_result", job=job)
    assert (got.created, got.port) == (True, 41000), got
    assert core_system.exists(f"{mk.AWG_DIR}/awg1.conf")
    assert agent.call("iface.params", iface="awg1").port == 41000, "модель не принята из созданного конфига"
    assert "awg1" in k.get()["ifaces"]
    out = repr(agent.call("job.wait", id=job, seconds=0))
    assert mk.priv(0x33) not in out, "ключ из вывода скрипта ушёл из службы хоста"


def test_define_over_an_existing_config_is_exists_and_leaves_it(core_system, core_as):
    mk.server(core_system)
    core_system.file(f"{mk.AWG_DIR}/awg1.conf", mk.conf_text(addrs=("10.8.2.1/24",), port=42000), 0o600)
    core_as("agent").call("iface.heads")                 # старт службы хоста: файл пересобран из модели
    before = core_system.read(f"{mk.AWG_DIR}/awg1.conf")
    mk.install_server_init(core_system)
    agent, job = _define(core_as)
    outcome.assert_ran(_finish(agent, job), "ok", how="exists")
    got = agent.call("iface.define_result", job=job)
    assert (got.created, got.port) == (False, 42000), got
    assert core_system.read(f"{mk.AWG_DIR}/awg1.conf") == before


def test_define_without_a_port_lets_the_script_choose(core_system, core_as):
    mk.server(core_system)
    mk.install_server_init(core_system)
    agent = core_as("agent")
    job = agent.call("iface.define", iface="awg1", subnet_prefix="10.8.2", listen_port=None).job
    outcome.assert_ran(_finish(agent, job), "ok", how="created")
    assert agent.call("iface.define_result", job=job).port == 41234


@pytest.mark.parametrize("why", ["arg_shape", "tool_missing", "module", "iface_down_removed"])
def test_a_refusal_of_the_script_is_the_job_outcome_with_its_code(core_system, core_as, why):
    mk.server(core_system)
    mk.install_server_init(core_system, fail=why)
    agent, job = _define(core_as)
    outcome.assert_ran(_finish(agent, job), "refused", why=why)
    err = agent.refused("iface.define_result", job=job)
    outcome.assert_refusal(err, "invalid", "unknown", path="job")


@pytest.mark.parametrize("iface, prefix", [("awglink1", "10.8.2"), ("awgpair0", "10.8.2"), ("awgrsv0", "10.8.2"),
                                           ("awgq0", "10.8.2"), ("all", "10.8.2"), ("awg1", "10.8"),
                                           ("awg1", "10.8.256"), ("awg1", "a.b.c"), ("awg1", "10.8.2.1")])
def test_a_link_name_a_program_word_or_a_prefix_out_of_shape_is_invalid_before_the_job(core_system, core_as,
                                                                                         iface, prefix):
    mk.server(core_system)
    mk.install_server_init(core_system)
    err = core_as("agent").refused("iface.define", iface=iface, subnet_prefix=prefix, listen_port=41000)
    assert err.name == "invalid", err
    assert core_system.calls(mk.SERVER_INIT) == [], "значение не по форме дошло до скрипта"


def test_a_second_define_while_one_runs_is_busy_job(core_system, core_as):
    mk.server(core_system)
    mk.install_server_init(core_system)
    core_system.program(mk.SERVER_INIT, gate="init", install=False, out="CREATED=1\n")
    agent, job = _define(core_as)
    core_system.wait_started(mk.SERVER_INIT)
    try:
        err = agent.refused("iface.define", iface="awg2", subnet_prefix="10.8.3", listen_port=41001)
        outcome.assert_refusal(err, "busy", "job", kind="ifdefine")
    finally:
        core_system.open_gate("init")
    _finish(agent, job)
    assert len(core_system.calls(mk.SERVER_INIT)) == 1


@pytest.mark.parametrize("job", ["0" * 16, "f" * 16])
def test_define_result_of_an_unknown_job_is_invalid_unknown(core_system, core_as, job):
    mk.Kernel(core_system)
    outcome.assert_refusal(core_as("agent").refused("iface.define_result", job=job), "invalid", "unknown",
                           path="job")


def test_define_result_of_a_running_job_is_invalid_unknown(core_system, core_as):
    mk.server(core_system)
    mk.install_server_init(core_system)
    core_system.program(mk.SERVER_INIT, gate="init2", install=False, out="CREATED=1\n")
    agent, job = _define(core_as)
    core_system.wait_started(mk.SERVER_INIT)
    try:
        outcome.assert_refusal(agent.refused("iface.define_result", job=job), "invalid", "unknown", path="job")
    finally:
        core_system.open_gate("init2")
    _finish(agent, job)


# ── retire ───────────────────────────────────────────────────────────────────
def _second(core_system, *, unit=True, up=True):
    k = mk.server(core_system)
    core_system.file(f"{mk.AWG_DIR}/awg1.conf", mk.conf_text(addrs=("10.8.2.1/24",), port=42000), 0o600)
    if up:
        k.up("awg1", addrs=["10.8.2.1/24"], port=42000, unit=unit)
    if not unit:
        k.edit(units={**k.units(), "awg-quick@awg1.service": {"active": False, "enabled": True}})
    return k


def test_retire_stops_the_unit_takes_it_off_autostart_and_keeps_the_config_as_old(core_system, core_as):
    k = _second(core_system)
    assert core_as("agent").call("iface.retire", iface="awg1") is True
    unit = k.units()["awg-quick@awg1.service"]
    assert (unit["active"], unit["enabled"]) == (False, False), unit
    assert "awg1" not in k.get()["ifaces"]
    assert core_system.exists(f"{mk.AWG_DIR}/awg1.conf.old") and not core_system.exists(f"{mk.AWG_DIR}/awg1.conf")


def test_an_interface_held_outside_its_unit_is_taken_down_by_awg_quick(core_system, core_as):
    k = _second(core_system, unit=False)
    assert core_as("agent").call("iface.retire", iface="awg1") is True
    assert "awg1" not in k.get()["ifaces"] and ["down", "awg1"] in k.quick()


def test_an_interface_that_was_not_up_is_false_and_still_off_autostart(core_system, core_as):
    k = _second(core_system, unit=False, up=False)
    assert core_as("agent").call("iface.retire", iface="awg1") is False
    assert k.units()["awg-quick@awg1.service"]["enabled"] is False


def test_the_steps_are_independent_and_the_first_failure_is_reported(core_system, core_as):
    """Интерфейс не опустился ни юнитом, ни по конфигу — отказ называет спуск, а снятие с
    автозагрузки всё равно сделано."""
    k = _second(core_system)
    k.fail("systemctl-stop")
    k.fail("quick-down")
    err = core_as("agent").refused("iface.retire", iface="awg1")
    outcome.assert_refusal(err, "failed", "down", program="awg-quick")
    assert k.units()["awg-quick@awg1.service"]["enabled"] is False, "отказ спуска бросил снятие с автозагрузки"


def test_a_unit_that_does_not_stop_is_taken_down_by_its_config_and_is_not_a_refusal(core_system, core_as):
    """Юнит не остановился, а интерфейс ещё в ядре — его снимает `awg-quick down` по конфигу;
    интерфейс опущен, отказа нет."""
    k = _second(core_system)
    k.fail("systemctl-stop")
    assert core_as("agent").call("iface.retire", iface="awg1") is True
    assert "awg1" not in k.get()["ifaces"] and ["down", "awg1"] in k.quick()
    assert k.units()["awg-quick@awg1.service"]["enabled"] is False


@pytest.mark.parametrize("iface", ["awg5", "awglink1", "awgpair0", "awgrsv0"])
def test_retire_without_a_config_or_of_a_link_is_invalid_before_any_program(core_system, core_as, iface):
    k = mk.server(core_system)
    if iface != "awg5":
        core_system.file(f"{mk.AWG_DIR}/{iface}.conf", "[Interface]\nListenPort = 51001\nTable = off\n", 0o600)
        k.up(iface)
    err = core_as("agent").refused("iface.retire", iface=iface)
    assert err.name == "invalid", err
    assert core_system.calls("systemctl") == [] and k.quick() == []


def test_a_refused_autostart_removal_names_the_step_the_program_and_its_errors(core_system, core_as):
    k = _second(core_system)
    k.fail("systemctl-disable", err="Failed to disable unit: Access denied\n")
    err = core_as("agent").refused("iface.retire", iface="awg1")
    outcome.assert_refusal(err, "failed", "disable", program="systemctl", code=1)
    assert "Access denied" in err.data["detail"], err.data


@pytest.mark.parametrize("err_text, said", [("awg-quick: device busy\n", "device busy"), ("", "")],
                         ids=["errors", "no-errors"])
def test_a_refused_take_down_carries_its_errors_and_never_the_hook_lines(core_system, core_as, err_text, said):
    k = _second(core_system)
    k.fail("systemctl-stop")
    core_system.program("awg-quick", code=1, out="[#] PostDown hook line\n", err=err_text, has=["down"])
    err = core_as("agent").refused("iface.retire", iface="awg1")
    outcome.assert_refusal(err, "failed", "down", program="awg-quick", code=1)
    assert said in err.data["detail"] and "hook" not in err.data["detail"], err.data
