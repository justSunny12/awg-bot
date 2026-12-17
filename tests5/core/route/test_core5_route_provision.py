"""`route.provision`, `route.provision_result` — развёртывание обвязки условной маршрутизации
заданием `routeprov`: юнит резолвера (нет — пакет), обвязка хоста, закрепление, линк — подряд,
отказавший шаг останавливает остальные.

Цена ошибки: шаг после отказавшего — линк поднят над необвязанным хостом, транзит уходит в
никуда; два развёртывания разом — перемешанные файлы обвязки; исход, где шаг назван не тот, —
бот советует чинить пакет, когда отказал скрипт; «задание идёт», прочитанное как исход, —
агент считает развёртывание сделанным.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.core.job.model import JOB_ID
from awgbot.core.route.model import PROVISION_S, STEP_S, UNIT_S, HostParams
from awgbot.core.route.provision import UPDATE_S

from tests5.core.route import _make
from tests5.core.route._make import HOST_SCRIPT, LINK_SCRIPT
from tests5.kit.core import outcome
from tests5.kit.core.system import SCRIPTS

NO_PACKAGE = {"code": 1, "err": "dpkg-query: no packages found matching dnsmasq-base\n"}
PARAMS = HostParams(subnet="10.8.1.0/24", dns1="10.8.1.1", dns2=None, admin_dns="10.255.53.53", iface="awg0")
VALUES = {"CLIENT_SUBNET": "10.8.1.0/24", "CLIENT_DNS_ADDR": "10.8.1.1", "ADMIN_DNS": "10.255.53.53", "AWG_IF": "awg0"}
ENV_FILE = "/etc/awg-bot/core/routing.env"


@pytest.fixture()
def scripts(core_system):
    core_system.dir("/etc/awg-bot/core")         # каталог настроек службы хоста кладёт установка
    core_system.script(HOST_SCRIPT)
    core_system.script(LINK_SCRIPT)
    core_system.program(HOST_SCRIPT, out="обвязка хоста: готово\n", install=False)
    core_system.program(LINK_SCRIPT, out="link: awglink up\n", install=False)
    core_system.program("dpkg-query", out="ii ")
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


def _run(core_as, *, put=True):
    agent = core_as("agent")
    if put:
        agent.call("route.host_put", params=PARAMS)
    job = agent.call("route.provision", keepalive="20-40").job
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


def test_without_the_program_package_the_package_goes_first(core_system, core_as, scripts):
    core_system.program("dpkg-query", **NO_PACKAGE)
    _agent, _job, ran = _run(core_as)
    outcome.assert_ran(ran, "ok")
    assert _steps(core_system)[0] == "apt", _steps(core_system)
    [install] = [c.args for c in core_system.calls("apt-get") if "install" in c.args]
    assert "dnsmasq-base" in install and "dnsmasq" not in install, "ставится системная служба, а нужна программа"


def test_a_failed_package_stops_everything_and_is_named(core_system, core_as, scripts):
    core_system.program("dpkg-query", **NO_PACKAGE)
    core_system.program("apt-get", code=100, err="E: Unable to locate package dnsmasq\n", args=["install"])
    agent, job, ran = _run(core_as)
    got = agent.call("route.provision_result", job=job)
    assert got.step == "apt", got
    outcome.assert_ran(got.ran, "refused", why="pkg_install")
    assert _steps(core_system) == ["apt"], "шаги после отказавшего пакета запускались"


@pytest.mark.parametrize("step, prog, args, why", [
    ("host", HOST_SCRIPT, ["--apply"], "nft_rejected"),
    ("pin", HOST_SCRIPT, ["--install-unit"], "arg_missing"),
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
    agent.call("route.host_put", params=PARAMS)
    job = agent.call("route.provision", keepalive="25-35").job
    core_system.wait_started(HOST_SCRIPT)
    try:
        outcome.assert_refusal(agent.refused("route.provision", keepalive="25-35"), "busy", "job")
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
    outcome.assert_refusal(core_as("agent").refused("route.provision", keepalive="25-35"), "unavailable", "scripts")


def _env_of(system, prog, mode):
    return [dict(c.env) for c in system.calls(prog) if list(c.args) == [mode]]


def test_every_step_gets_the_accepted_values_and_the_link_its_own(core_system, core_as, scripts):
    _run(core_as)
    for mode in ("--apply", "--install-unit"):
        (env,) = _env_of(core_system, HOST_SCRIPT, mode)
        assert {k: env.get(k) for k in VALUES} == VALUES, (mode, env)
        assert "CLIENT_DNS2_ADDR" not in env, env
    (link,) = _env_of(core_system, LINK_SCRIPT, "--apply")
    assert link.get("CLIENT_SUBNET") == "10.8.1.0/24" and link.get("LINK_KEEPALIVE") == "20-40", link
    assert link.get("AWG_CONF_DIR"), link


def test_the_link_step_names_the_link_the_agent_records(core_system, core_as, scripts):
    """Агент записывает линком обвязки `model.LINK`: шаг называет скрипту то же имя, а не полагается на его умолчание."""
    from awgbot.core.route.model import LINK
    _run(core_as)
    (link,) = _env_of(core_system, LINK_SCRIPT, "--apply")
    assert link.get("LINK_IF") == LINK, link


def test_without_accepted_values_nothing_starts(core_system, core_as, scripts):
    outcome.assert_refusal(core_as("agent").refused("route.provision", keepalive="25-35"), "unavailable", "params")
    assert _steps(core_system) == []


def test_a_keepalive_out_of_shape_is_invalid(core_system, core_as, scripts):
    agent = core_as("agent")
    agent.call("route.host_put", params=PARAMS)
    assert agent.refused("route.provision", keepalive="25-35;x").name == "invalid"
    assert _steps(core_system) == []


def test_the_values_outlive_a_restart_of_the_host_service(core_system, core_env, core_as, scripts):
    core_as("agent").call("route.host_put", params=PARAMS)
    lazy, again = _make.restarted(core_env)
    try:
        job = again.call("route.provision", keepalive="25-35").job
        _make.finish(again, job, "routeprov", PROVISION_S)
    finally:
        lazy.close()
    (env,) = _env_of(core_system, HOST_SCRIPT, "--apply")
    assert {k: env.get(k) for k in VALUES} == VALUES, env


def test_the_same_values_change_nothing_and_new_ones_reset_only_the_dns_table(core_system, core_as, scripts):
    core_system.file(_make.PINNED, "[Unit]\n")
    agent = core_as("agent")
    assert agent.call("route.host_put", params=PARAMS) is True
    first = core_system.read(ENV_FILE)
    assert core_system.mode(ENV_FILE) & 0o777 == 0o600
    assert b"CLIENT_SUBNET=10.8.1.0/24\n" in first and b"AWG_IF=awg0\n" in first
    before = len(core_system.calls(HOST_SCRIPT))
    assert agent.call("route.host_put", params=PARAMS) is False
    assert len(core_system.calls(HOST_SCRIPT)) == before, "тот же образ тронул хост"
    other = HostParams(subnet="10.9.1.0/24", dns1="10.9.1.1", dns2="10.9.1.2", admin_dns="10.255.53.53", iface="awg1")
    assert agent.call("route.host_put", params=other) is True
    new = [list(c.args) for c in core_system.calls(HOST_SCRIPT)][before:]
    assert new == [["--dns-table"]], new
    (env,) = _env_of(core_system, HOST_SCRIPT, "--dns-table")[-1:]
    assert env.get("CLIENT_SUBNET") == "10.9.1.0/24" and env.get("CLIENT_DNS2_ADDR") == "10.9.1.2", env
    assert b"CLIENT_SUBNET=10.9.1.0/24\n" in core_system.read(ENV_FILE)


def test_the_tick_puts_back_a_hand_edited_or_an_older_env_file(core_system, core_as, core_tick, scripts):
    agent = core_as("agent")
    agent.call("route.host_put", params=PARAMS)
    older = core_system.read(ENV_FILE)
    agent.call("route.host_put", params=HostParams(subnet="10.9.1.0/24", dns1="10.9.1.1", dns2=None,
                                                    admin_dns="10.255.53.53", iface="awg0"))
    accepted = core_system.read(ENV_FILE)
    core_system.file(ENV_FILE, accepted.decode() + "CLIENT_SUBNET=192.0.2.0/24\n", mode=0o600)
    core_tick()
    assert core_system.read(ENV_FILE) == accepted, "правка руками осталась"
    core_system.file(ENV_FILE, older, mode=0o600)        # возврат каталога настроек снимком данных
    core_tick()
    assert core_system.read(ENV_FILE) == accepted, "прежний файл остался"


# ── форма значений, файл и образ ─────────────────────────────────────────────

V6 = "2606:4700:4700::1111"


@pytest.mark.parametrize("field", ["dns1", "dns2"])
def test_an_ipv6_dns_address_of_the_devices_is_refused_by_the_wire_form(core_system, core_as, scripts, field):
    """Адреса DNS устройств — только IPv4: IPv6 отвергается формой провода, обвязка не трогается."""
    core_system.file(_make.PINNED, "[Unit]\n")
    params = HostParams(**{**PARAMS.__dict__, field: V6})
    outcome.assert_refusal(core_as("agent").refused("route.host_put", params=params), "invalid", "shape")
    assert not core_system.exists(ENV_FILE)
    assert core_system.calls(HOST_SCRIPT) == []


@pytest.mark.parametrize("field, value", [("dns1", "10.8.1.1;id"), ("subnet", "10.8.1.1/24"), ("iface", "awg 0")])
def test_values_out_of_shape_are_invalid_and_change_nothing(core_system, core_as, scripts, field, value):
    params = HostParams(**{**PARAMS.__dict__, field: value})
    assert core_as("agent").refused("route.host_put", params=params).name == "invalid"
    assert not core_system.exists(ENV_FILE)
    assert core_system.calls(HOST_SCRIPT) == []


def test_the_same_values_put_back_a_hand_edited_file_without_the_scripts(core_system, core_as, scripts):
    core_system.file(_make.PINNED, "[Unit]\n")
    agent = core_as("agent")
    agent.call("route.host_put", params=PARAMS)
    accepted = core_system.read(ENV_FILE)
    before = len(core_system.calls(HOST_SCRIPT))
    core_system.file(ENV_FILE, "CLIENT_SUBNET=192.0.2.0/24\n", mode=0o600)
    assert agent.call("route.host_put", params=PARAMS) is False
    assert core_system.read(ENV_FILE) == accepted
    assert len(core_system.calls(HOST_SCRIPT)) == before


def test_new_values_where_the_binding_is_not_pinned_run_no_script(core_system, core_as, scripts):
    agent = core_as("agent")
    agent.call("route.host_put", params=PARAMS)
    agent.call("route.host_put", params=HostParams(subnet="10.9.1.0/24", dns1="10.9.1.1", dns2=None,
                                                    admin_dns="10.255.53.53", iface="awg0"))
    assert core_system.calls(HOST_SCRIPT) == []


def test_an_image_out_of_shape_on_disk_is_no_values(core_system, core_as, scripts):
    """Образ читается с диска и проверяется ещё раз: испорченный — значений нет, развёртывание отказывает."""
    agent = core_as("agent")
    agent.call("route.host_put", params=PARAMS)
    root = core_system.file("/probe-root", "").parent
    (image,) = [p for p in root.rglob("route.host.json")]
    image.write_text(image.read_text(encoding="utf-8").replace("10.8.1.0/24", "10.8.1.0/24;id"), encoding="utf-8")
    outcome.assert_refusal(agent.refused("route.provision", keepalive="25-35"), "unavailable", "params")
    assert _steps(core_system) == []


@pytest.mark.parametrize("field, value", [("dns1", "10.8.1.1"), ("dns2", "10.8.1.2")])
def test_an_ipv6_dns_address_in_the_image_on_disk_is_no_values(core_system, core_as, core_tick, scripts, caplog,
                                                                field, value):
    """Образ с диска (откат, правка руками) с IPv6-адресом DNS устройств — значений нет: такт файл окружения не
    пишет, строка журнала — одна на образ; новые значения агента файл приводят."""
    agent = core_as("agent")
    with_dns2 = HostParams(**{**PARAMS.__dict__, "dns2": "10.8.1.2"})
    agent.call("route.host_put", params=with_dns2)
    accepted = core_system.read(ENV_FILE)
    root = core_system.file("/probe-root", "").parent
    (image,) = [p for p in root.rglob("route.host.json")]
    text = image.read_text(encoding="utf-8")
    assert text.count(f'"{value}"') == 1, text
    image.write_text(text.replace(f'"{value}"', f'"{V6}"'), encoding="utf-8")
    core_system.remove(ENV_FILE)
    with caplog.at_level(logging.ERROR, logger="awgbot.core"):
        for _ in range(3):
            core_tick()
    assert not core_system.exists(ENV_FILE), f"такт записал файл по образу с IPv6 в {field}"
    told = [r for r in caplog.records if r.name == "awgbot.core" and r.levelno >= logging.ERROR]
    assert len(told) == 1, f"строк журнала об образе не по форме: {len(told)}"
    assert agent.call("route.host_put", params=with_dns2) is True
    assert core_system.read(ENV_FILE) == accepted


# ── пакет резолвера судится по dpkg, а не по юниту на диске ─────────────────
@pytest.mark.parametrize("status", ["iF ", "iU ", "rc ", "iiR", "iH ", "iF\n"])
def test_a_present_unit_with_an_unfinished_package_still_installs_the_package(core_system, core_as, scripts, status):
    """Юнит ложится раньше, чем пакет настроен: оборванный `apt` оставлял юнит, и развёртывание
    шаг пакета больше не звало — обвязка без резолвера считалась развёрнутой. `iiR` — пакет на
    месте, но dpkg требует переустановки."""
    core_system.program("dpkg-query", out=status)
    _agent, _job, ran = _run(core_as)
    outcome.assert_ran(ran, "ok")
    assert _steps(core_system)[0] == "apt", _steps(core_system)
    [ask] = core_system.calls("dpkg-query")
    assert "dnsmasq-base" in ask.args, ask.argv
    assert "--showformat=${db:Status-Abbrev}" in ask.args, ask.argv


@pytest.mark.parametrize("answer", [{"out": "ii "}, {"out": "hi "}, {"out": "ri "}, {"out": "ii \n"}])
def test_an_installed_package_needs_no_package_step(core_system, core_as, scripts, answer):
    """Судит вторая буква статуса, не первая: `ii`, `hi` (придержан), `ri` — пакет на месте."""
    core_system.program("dpkg-query", **answer)
    _agent, _job, ran = _run(core_as)
    outcome.assert_ran(ran, "ok")
    assert "apt" not in _steps(core_system), _steps(core_system)


@pytest.mark.parametrize("code", [0, 100])
def test_an_installed_package_is_marked_as_installed_by_hand(core_system, core_as, scripts, code):
    """На хостах прежних установок программа стоит зависимостью пакета dnsmasq: без пометки `apt purge dnsmasq`
    и `apt autoremove` унесли бы её. Отказ пометки развёртывание не останавливает: программа на месте."""
    core_system.program("apt-mark", code=code, err="E: DUMMY\n" if code else "")
    _agent, _job, ran = _run(core_as)
    outcome.assert_ran(ran, "ok")
    [mark] = core_system.calls("apt-mark")
    assert mark.args[0] == "manual" and mark.args[-1] == "dnsmasq-base", mark.argv
    assert "DPkg::Lock::Timeout=120" in mark.args, mark.argv


@pytest.mark.parametrize("answer", [{"out": "un "}, {"out": "pn "}, NO_PACKAGE])
def test_an_absent_package_is_installed_even_with_a_foreign_dnsmasq_unit(core_system, core_as, scripts, answer):
    """`un`, `pn` и код 1 — программы резолвера на хосте нет: пакет ставится. Чужой юнит
    dnsmasq на хосте ничего не решает — развёртывание о нём не спрашивает."""
    core_system.program("systemctl", out="UNIT FILE STATE PRESET\ndnsmasq.service enabled enabled\n")
    core_system.program("dpkg-query", **answer)
    _agent, _job, ran = _run(core_as)
    outcome.assert_ran(ran, "ok")
    assert _steps(core_system)[0] == "apt", _steps(core_system)
    assert not [c for c in core_system.calls("systemctl") if "dnsmasq" in " ".join(c.args)], "спрашивал о чужом юните"


def _unit_refused(core_system, core_as, end, why=None):
    agent, job, _ran = _run(core_as)
    got = agent.call("route.provision_result", job=job)
    assert got.step == "unit", got
    outcome.assert_ran(got.ran, end, **({"why": why} if why else {}))
    assert _steps(core_system) == [], "шаги шли без ответа о пакете"


def test_without_dpkg_query_the_unit_step_is_refused(core_system, core_as, scripts):
    core_system.uninstall("dpkg-query")
    _unit_refused(core_system, core_as, "refused", "tool_missing")


def test_a_failing_package_read_is_a_refusal_of_the_unit_step(core_system, core_as, scripts):
    core_system.program("dpkg-query", code=2, err="dpkg-query: error: parsing file\n")
    _unit_refused(core_system, core_as, "refused", "read")


@pytest.mark.parametrize("out", ["", "=ii ", "ii x", "i", "ii ii "])
def test_a_package_status_out_of_shape_is_a_refusal_of_the_unit_step(core_system, core_as, scripts, out):
    """Статус не по форме — не «пакет не доустановлен»: иначе ошибка формата вопроса шла бы
    шагом пакета на каждом развёртывании, а не громким отказом."""
    core_system.program("dpkg-query", out=out)
    _unit_refused(core_system, core_as, "refused", "read")


def test_the_provision_deadline_covers_every_step_at_its_own_limit():
    """Срок ожидания итога у агента — не короче худшего задания: два вопроса шага `unit` и
    четыре шага, каждый до своего срока."""
    assert PROVISION_S == 2 * UNIT_S + 4 * STEP_S


def test_a_silent_package_read_is_a_timeout_of_the_unit_step(core_system, core_scaled, core_as, scripts):
    core_scaled(UNIT_S)
    core_system.program("dpkg-query", hang=True)
    _unit_refused(core_system, core_as, "timeout")


def test_the_package_step_updates_the_lists_first_and_both_calls_wait_for_the_dpkg_lock(core_system, core_as,
                                                                                         scripts):
    """На свежем хосте замок dpkg первые минуты держат плановые обновления системы: без ожидания
    установка отказывала сразу. Списки обновляются до установки — кандидат на свежем образе."""
    core_system.program("dpkg-query", **NO_PACKAGE)
    _, _, ran = _run(core_as)
    outcome.assert_ran(ran, "ok", how="done")
    calls = [c.args for c in core_system.calls("apt-get")]
    assert [a[0] for a in calls] == ["update", "install"], calls
    for args in calls:
        i = args.index("-o")
        assert args[i + 1] == "DPkg::Lock::Timeout=120", args


@pytest.mark.parametrize("answer", [
    {"code": 100, "err": "E: Some index files failed to download\n"},
    {"hang": True},
])
def test_a_failed_or_cut_list_update_does_not_stop_the_install(core_system, core_scaled, core_as, scripts, answer):
    """Сломанный сторонний источник роняет обновление списков, а установка со старыми списками
    проходит: шаг судит установка, как в скриптах поставки и до обновления списков вовсе."""
    core_scaled(UNIT_S)
    core_system.program("dpkg-query", **NO_PACKAGE)
    core_system.program("apt-get", args=["update"], **answer)
    _, _, ran = _run(core_as)
    outcome.assert_ran(ran, "ok", how="done")
    assert [c.args[0] for c in core_system.calls("apt-get")] == ["update", "install"]
    assert _steps(core_system)[0] == "apt", _steps(core_system)


def test_after_a_failed_list_update_the_install_still_judges_the_step(core_system, core_as, scripts):
    core_system.program("dpkg-query", **NO_PACKAGE)
    core_system.program("apt-get", code=100, args=["update"])
    core_system.program("apt-get", code=100, err="E: Unable to locate package dnsmasq\n", args=["install"])
    agent, job, _ = _run(core_as)
    got = agent.call("route.provision_result", job=job)
    assert got.step == "apt", got
    outcome.assert_ran(got.ran, "refused", why="pkg_install")
    assert _steps(core_system) == ["apt"], _steps(core_system)


def test_the_list_update_and_the_install_fit_the_package_step_limit():
    """Обновление списков — доля срока шага `apt`: срок развёртывания не растёт."""
    assert 0 < UPDATE_S < STEP_S
