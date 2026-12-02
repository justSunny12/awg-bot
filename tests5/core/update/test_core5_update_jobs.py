"""Установка и задания службы хоста друг друга не перекрывают: идёт задание — `update.apply`,
`update.restore`, `update.revert` отвечают `busy{why: job, kind}`; идёт установка — вход заданий
отвечает `busy{why: update}`; `update.state` называет идущие виды отдельно от замка установки.

Цена ошибки: установка, начатая посреди задания, останавливает службу хоста, и шаг задания
(пакет, скрипт поставки) обрывается — хост остаётся наполовину переделанным, а след на диске
выдаёт его за готовый; задание, начатое посреди установки, обрывает уже она сама; «занято»,
оставившее архив во временном каталоге, копит сотни мегабайт на каждом повторе.
"""
from __future__ import annotations

import os
import tempfile
import threading

import pytest

from awgbot.core.route.model import PROVISION_S

from tests5.core.route import _make as route
from tests5.core.route._make import HOST_SCRIPT, LINK_SCRIPT
from tests5.core.route.test_core5_route_provision import PARAMS, UNITS_WITH
from tests5.core.update import _make as mk
from tests5.kit.core import outcome


@pytest.fixture()
def routed(core_system, core_env):
    """Хост с установщиком и обвязкой маршрутизации, которую можно развернуть заданием."""
    mk.installer(core_system)
    mk.delivery(core_system, core_env)
    core_system.dir("/etc/awg-bot/core")
    core_system.script(HOST_SCRIPT)
    core_system.script(LINK_SCRIPT)
    core_system.program("systemctl", out=UNITS_WITH, has=["list-unit-files"])
    core_system.program("dpkg-query", out="ii ")
    return core_system


@pytest.fixture()
def held(routed, core_as):
    """Идёт задание `routeprov`: его скрипт ждёт ворот `hold`. `release()` — открыть и дождаться итога."""
    routed.program(HOST_SCRIPT, args=["--apply"], gate="hold", install=False)
    agent = core_as("agent")
    agent.call("route.host_put", params=PARAMS)
    job = agent.call("route.provision", keepalive="20-40").job
    routed.wait_started(HOST_SCRIPT)
    done: list[bool] = []

    def release() -> None:
        if not done:
            done.append(True)
            routed.open_gate("hold")
            route.finish(agent, job, "routeprov", PROVISION_S)
    yield release
    release()


def _fd(data: bytes) -> int:
    with tempfile.TemporaryFile() as f:
        f.write(data)
        f.flush()
        fd = os.dup(f.fileno())
    os.lseek(fd, 0, os.SEEK_SET)
    return fd


def _apply(caller, *, refused: bool):
    data = mk.archive()
    fd = _fd(data)
    try:
        kw = {"archive": fd, "sig": mk.sign(data), "hold": "", "sha256": mk.sha(data)}
        return caller.refused("update.apply", **kw) if refused else caller.call("update.apply", **kw)
    finally:
        os.close(fd)


def _tmp(system) -> list[str]:
    return sorted(p.name for p in system.path("/tmp").iterdir())


def _busy_job(err) -> None:
    outcome.assert_refusal(err, "busy", "job")
    assert err.data.get("kind") == "routeprov", err


def test_a_running_job_holds_off_install_revert_and_restore_and_leaves_nothing(core_system, core_as, held):
    agent = core_as("agent")
    copy = mk.backup(core_system)
    _busy_job(_apply(agent, refused=True))
    _busy_job(agent.refused("update.restore", copy=copy))
    _busy_job(agent.refused("update.revert"))
    assert mk.spawns(core_system) == [], "установщик запущен посреди задания"
    assert _tmp(core_system) == [], "занятость оставила файлы во временном каталоге"
    assert core_system.exists(copy), "копию из чата убрали, хотя восстановление не начато"


def test_commit_and_alive_stop_nothing_and_do_not_wait_for_jobs(core_system, core_as, held):
    agent = core_as("agent")
    agent.call("update.commit")
    agent.call("update.alive")
    assert [mk.command(core_system, c)[0] for c in mk.spawns(core_system)] == ["__update_commit", "__update_guard"]


def test_once_the_job_is_over_the_install_is_taken(core_system, core_as, held):
    held()
    got = _apply(core_as("agent"), refused=False)
    assert got.signed is True
    assert [mk.command(core_system, c)[0] for c in mk.spawns(core_system)] == ["update"]


def test_revert_while_an_installer_holds_the_lock_is_busy_update(routed, core_as):
    mk.live_installer(routed)
    outcome.assert_refusal(core_as("agent").refused("update.revert"), "busy", "update")
    assert mk.spawns(routed) == []


# ── вход заданий ────────────────────────────────────────────────────────────
def _provision(core_as):
    agent = core_as("agent")
    agent.call("route.host_put", params=PARAMS)
    return agent.refused("route.provision", keepalive="20-40")


def test_a_live_installer_holds_off_a_new_job(routed, core_as):
    mk.live_installer(routed)
    outcome.assert_refusal(_provision(core_as), "busy", "update")
    assert routed.calls(HOST_SCRIPT) == [] and routed.calls("systemctl") == [], "задание началось посреди установки"


def test_an_archive_being_handed_over_holds_off_a_new_job(routed, core_as):
    routed.program(mk.SPAWN, gate="spawn")
    t = threading.Thread(target=lambda: _apply(core_as("agent"), refused=False), daemon=True)
    t.start()
    try:
        routed.wait_started(mk.SPAWN)
        outcome.assert_refusal(_provision(core_as), "busy", "update")
    finally:
        routed.open_gate("spawn")
        t.join(30)
    assert routed.calls(HOST_SCRIPT) == []


def test_an_unreadable_installer_mark_is_not_free(routed, core_as):
    routed.unreadable(mk.MARK)
    outcome.assert_refusal(_provision(core_as), "failed", "read")
    assert routed.calls(HOST_SCRIPT) == []


# ── update.state ────────────────────────────────────────────────────────────
def test_state_names_the_running_kinds_apart_from_the_install_lock(core_as, held):
    got = core_as("agent").call("update.state")
    assert (got.busy, got.jobs) == (False, ("routeprov",)), got
    held()
    got = core_as("agent").call("update.state")
    assert (got.busy, got.jobs) == (False, ()), got


def test_state_with_a_live_installer_is_busy_and_names_no_jobs(routed, core_as):
    mk.live_installer(routed)
    got = core_as("agent").call("update.state")
    assert (got.busy, got.jobs) == (True, ()), got
