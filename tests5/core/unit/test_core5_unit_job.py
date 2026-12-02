"""`unit.state` отдаёт, стоит ли за юнитом задание systemd (`job`).

Цена ошибки: юнит, чей запуск ждёт другого юнита по порядку, systemd показывает `inactive` — без задания агент не
отличит его от остановленного и замерит шлюз до обвязки или перевыставит её поверх стоящего запуска.
"""
from __future__ import annotations

import pytest

NAME = "awg-link-gw.service"
BASE = "ActiveState=inactive\nUnitFileState=enabled\nResult=success\n"


@pytest.mark.parametrize("job, want", [("Job=4711\n", True), ("Job=\n", False), ("Job=0\n", False), ("", False)],
                         ids=["number", "empty", "zero", "absent"])
def test_the_job_is_a_nonempty_job_number(core_system, core_as, job, want):
    core_system.program("systemctl", out=BASE + job, has=[NAME])
    got = core_as("agent").call("unit.state", name=NAME)
    assert (got.active, got.job) == ("inactive", want), got


def test_the_job_property_is_asked_with_the_others(core_system, core_as):
    core_system.program("systemctl", out=BASE + "Job=4711\n", has=[NAME])
    core_as("agent").call("unit.state", name=NAME)
    shows = [c.args for c in core_system.calls("systemctl") if NAME in c.args]
    assert shows and all("--property=Job" in a and "--property=ActiveState" in a for a in shows), shows


def test_a_silent_systemd_has_no_job(core_system, core_as):
    core_system.program("systemctl", code=1, err="Failed to connect to bus: No such file or directory\n")
    got = core_as("agent").call("unit.state", name=NAME)
    assert (got.active, got.file_state, got.result, got.job) == ("", "", "", False), got
