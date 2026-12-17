"""`host.sshd_port_put` — смена порта sshd заданием `sshdport` с проверками до перезапуска и
откатом файлов; исход — `job.wait`, данные причины — `host.port_put_result`.

Цена ошибки: провал после записи, оставивший файлы новыми, — sshd при следующей
перезагрузке встаёт на порту, которого не ждут ни фильтр, ни человек (потеря SSH-доступа);
второй `Port` в drop-in'е не погашен — sshd слушает оба порта; две смены разом —
перемешанные файлы и два перезапуска; порт, заданный через ListenAddress, переписанный
молча, — sshd так и слушает прежний.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.core.host import sshd as sshd_mod
from awgbot.core.host.model import PORT_PUT_S
from awgbot.core.job.model import JOB_ID, WAIT_MAX

from tests5.kit.core import models, outcome
from tests5.kit.core.models import SSHD_DROPINS, SSHD_MAIN, SshdWorld

CLOUD = f"{SSHD_DROPINS}/10-cloud.conf"


def _world(system, **kw):
    world = SshdWorld(system, **kw)
    world.put("10-cloud.conf", "Port 22\nPasswordAuthentication no\n")
    world.set(listening=[22])
    return world


def _finish(agent, job):
    """Исход задания через `job.wait` (по `WAIT_MAX` за вызов, всего — потолок задания)."""
    for _ in range(PORT_PUT_S // WAIT_MAX + 2):
        got = agent.call("job.wait", id=job, seconds=WAIT_MAX)
        if got.ran is not None:
            assert got.kind == "sshdport" and got.id == job, got
            return got.ran
    raise AssertionError(f"задание {job} не кончилось за потолок {PORT_PUT_S} с")


def _put(core_as, port):
    agent = core_as("agent")
    started = agent.call("host.sshd_port_put", port=port)
    assert len(started.job) == JOB_ID and all(c in "0123456789abcdef" for c in started.job), started
    return agent, started.job


def test_the_port_moves_in_every_file_and_sshd_listens_on_it(core_system, core_as):
    world = _world(core_system)
    agent, job = _put(core_as, 2222)
    outcome.assert_ran(_finish(agent, job), "ok", how="done")
    assert models._config_ports(str(core_system.root)) == [2222], "sshd -T назвал бы не ровно новый порт"
    assert world.get()["listening"] == [2222] and world.get()["restarts"], world.get()
    res = agent.call("host.port_put_result", job=job)
    assert res.path is None and res.program is None and res.ports == (2222,), res
    assert SSHD_MAIN in {core_system.logical(p) for p in res.written}, res


def test_under_socket_activation_the_socket_gets_its_dropin(core_system, core_as):
    world = _world(core_system, socket=True)
    agent, job = _put(core_as, 2222)
    outcome.assert_ran(_finish(agent, job), "ok", how="done")
    assert world.get()["listening"] == [2222], world.get()
    assert any(p.startswith(models.SSHD_SOCKET_DROPIN) for p in world.configs()), world.configs()


@pytest.mark.parametrize("setup, why", [
    (dict(check_ok=False), "sshd_check"),
    (dict(effective=[22]), "sshd_effective"),
])
def test_a_check_that_fails_before_the_restart_puts_every_file_back_and_restarts_nothing(core_system, core_as,
                                                                                         setup, why):
    world = _world(core_system, **setup)
    before = world.configs()
    agent, job = _put(core_as, 2222)
    outcome.assert_ran(_finish(agent, job), "refused", why=why)
    assert world.configs() == before, "файлы конфига не вернулись к прежним"
    assert world.get()["restarts"] == [], "перезапуск при непрошедшей проверке"
    if why == "sshd_effective":
        assert agent.call("host.port_put_result", job=job).ports == (22,)


def test_a_port_set_through_listen_address_is_refused_before_any_write(core_system, core_as):
    world = _world(core_system)
    world.put("20-listen.conf", "ListenAddress 0.0.0.0:22\n")
    before = world.configs()
    agent, job = _put(core_as, 2222)
    outcome.assert_ran(_finish(agent, job), "refused", why="sshd_listen")
    assert world.configs() == before
    res = agent.call("host.port_put_result", job=job)
    assert core_system.logical(res.path or "") == f"{SSHD_DROPINS}/20-listen.conf", res


@pytest.mark.parametrize("socket", [False, True])
@pytest.mark.parametrize("setup, why", [("silent", "sshd_silent"), ("fail_restart", "sshd_restart")])
def test_a_failure_after_the_restart_rolls_the_files_back_and_restarts_again(core_system, core_as, core_scaled, setup,
                                                                             why, socket):
    world = _world(core_system, socket=socket)
    before = world.configs()
    if setup == "silent":
        core_scaled(sshd_mod.LISTEN_S)                  # слушателя ждут не пять секунд, а доли
        world.set(silent=True)
    else:
        world.set(fail_restart=1)
    agent, job = _put(core_as, 2222)
    outcome.assert_ran(_finish(agent, job), "refused", why=why)
    assert world.configs() == before, "после провала перезапуска файлы остались новыми"
    if setup == "fail_restart":
        assert len(world.get()["restarts"]) >= 2, "перезапуск обратно на прежних файлах не шёл"
    if socket:
        assert not world.system.tree(models.SSHD_SOCKET_DROPIN), "drop-in сокета остался после отката"
        verbs = [" ".join(c.argv[1:]) for c in core_system.calls("systemctl")]
        reload_at = max(i for i, v in enumerate(verbs) if v == "daemon-reload")
        assert verbs[-1] == "restart ssh.socket" and reload_at < len(verbs) - 1, verbs
        failed_at = [i for i, v in enumerate(verbs) if v == "restart ssh.socket"][0]
        assert failed_at < reload_at, "сокет перезапущен обратно до перечитки юнитов без drop-in'а"


def test_a_rollback_command_that_refuses_is_logged(core_system, core_as, caplog):
    """Перезапуск обратно отказал — откат не молчит: строка в журнал службы хоста с кодом."""
    world = _world(core_system)
    world.set(fail_restart=2)
    with caplog.at_level(logging.ERROR, logger="awgbot.core"):
        agent, job = _put(core_as, 2222)
        outcome.assert_ran(_finish(agent, job), "refused", why="sshd_restart")
    told = [r for r in caplog.records if r.name == "awgbot.core" and r.levelno == logging.ERROR and 1 in r.args]
    assert told, [r.getMessage() for r in caplog.records]


def test_without_sshd_on_the_host_the_job_names_the_missing_tool(core_system, core_as):
    world = _world(core_system)
    before = world.configs()
    core_system.uninstall("sshd")
    agent, job = _put(core_as, 2222)
    outcome.assert_ran(_finish(agent, job), "refused", why="tool_missing")
    assert agent.call("host.port_put_result", job=job).program == "sshd"
    assert world.configs() == before


def test_a_second_change_while_the_first_runs_is_busy_and_reads_go_alongside(core_system, core_as):
    world = _world(core_system)
    core_system.program("sshd", args=["-t"], gate="check", handler="hostprog:world_sshd",
                        state=world.state)
    agent, job = _put(core_as, 2222)
    core_system.wait_started("sshd")
    try:
        err = agent.refused("host.sshd_port_put", port=2223)
        outcome.assert_refusal(err, "busy", "job", kind="sshdport")
        running = agent.call("job.running")
        assert [j.id for j in running] == [job] and running[0].ran is None, running
        assert agent.call("job.wait", id=job, seconds=0).ran is None, "ожидание с нулём секунд ответило не сразу"
        outcome.assert_refusal(agent.refused("host.port_put_result", job=job), "invalid", "unknown")
        assert agent.call("host.port_busy", port=22) is not None, "чтение не шло рядом с заданием"
    finally:
        core_system.open_gate("check")
    outcome.assert_ran(_finish(agent, job), "ok", how="done")
    assert agent.call("job.running") == ()


def test_the_result_of_an_unknown_job_is_invalid(core_as):
    err = core_as("agent").refused("host.port_put_result", job="f" * JOB_ID)
    outcome.assert_refusal(err, "invalid", "unknown")


@pytest.mark.parametrize("port", [0, 65536, -1])
def test_a_port_out_of_shape_starts_no_job_and_runs_nothing(core_system, core_as, port):
    _world(core_system)
    agent = core_as("agent")
    agent.hello()
    before = len(core_system.calls())
    with pytest.raises(Exception) as e:
        agent.raw("host.sshd_port_put", {"port": port})
    assert getattr(e.value, "name", None) == "invalid", e.value
    assert len(core_system.calls()) == before and agent.call("job.running") == ()


# ── socket-активация: оба семейства и порт по факту ─────────────────────────
def _dumps(core_system):
    return [c for c in core_system.calls("sshd") if "-T" in c.argv]


def test_under_socket_activation_the_new_port_listens_on_ipv4_and_ipv6(core_system, core_as):
    """Сокет Ubuntu — ipv6-only: голый порт в drop-in'е оставил бы sshd только на IPv6."""
    world = _world(core_system, socket=True)
    agent, job = _put(core_as, 2222)
    outcome.assert_ran(_finish(agent, job), "ok", how="done")
    assert sorted(map(tuple, world.get()["addrs"])) == [("0.0.0.0", 2222), ("[::]", 2222)], world.get()
    [dropin] = [v for p, v in world.configs().items() if p.startswith(models.SSHD_SOCKET_DROPIN)]
    streams = [ln for ln in dropin.decode().splitlines() if ln.startswith("ListenStream=")]
    assert streams == ["ListenStream=", "ListenStream=0.0.0.0:2222", "ListenStream=[::]:2222"], streams
    assert "BindIPv6Only=ipv6-only" in dropin.decode().splitlines(), "без ipv6-only `[::]` занял бы и IPv4"


@pytest.mark.parametrize("socket", [False, True])
def test_a_listener_only_on_ipv6_is_silent_and_every_file_comes_back(core_system, core_as, core_scaled, socket):
    """Новый порт слушается только на IPv6 — вход по IPv4 закрыт: провал с откатом, как без слушателя."""
    core_scaled(sshd_mod.LISTEN_S)                      # слушателя ждут не пять секунд, а доли
    world = _world(core_system, socket=socket)
    before = world.configs()
    world.set(only6=True)
    agent, job = _put(core_as, 2222)
    outcome.assert_ran(_finish(agent, job), "refused", why="sshd_silent")
    assert world.configs() == before, "после слушателя только на IPv6 файлы остались новыми"
    assert len(world.get()["restarts"]) >= 2, "перезапуск обратно на прежних файлах не шёл"


def test_after_the_move_under_socket_activation_the_listening_port_comes_from_the_socket(core_system, core_as):
    """Служба sshd остановлена сменой порта, /run/sshd ушёл с ней, `sshd -T` отказывает —
    порт берётся из сокетов ssh.socket, а не «не узнать»."""
    _world(core_system, socket=True)
    agent, job = _put(core_as, 2222)
    outcome.assert_ran(_finish(agent, job), "ok", how="done")
    core_system.program("sshd", code=255, err="Missing privilege separation directory: /run/sshd\n", args=["-T"])
    dumps = len(_dumps(core_system))
    assert agent.call("host.sshd_listening") == (2222,)
    assert len(_dumps(core_system)) == dumps, "при сокете на порту `sshd -T` не нужен"
