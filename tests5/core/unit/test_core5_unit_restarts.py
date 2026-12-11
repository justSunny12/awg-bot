"""`unit.state` отдаёт счётчик самоперезапусков systemd (`NRestarts`) тем же чтением, что и состояние.

Цена ошибки: идущий прогон обвязки после отказа systemd показывает `activating` с заданием и итогом `success` — без
счётчика агент не отличит его от первого прогона: обвязка, падающая раз в минуту, зеленеет на каждом такте, заставшем
очередную попытку, и тревога не набирается. Непрочитанный счётчик, принятый за ноль, — то же самое молча.
"""
from __future__ import annotations

import pytest

NAME = "awg-link-gw.service"
BASE = "ActiveState=activating\nUnitFileState=enabled\nResult=success\nJob=4711\n"


@pytest.mark.parametrize("line, want", [("NRestarts=3\n", 3), ("NRestarts=0\n", 0), ("NRestarts=\n", None),
                                        ("", None), ("NRestarts=n/a\n", None), ("NRestarts=-1\n", None)],
                         ids=["three", "zero", "empty", "absent", "word", "negative"])
def test_the_restart_counter_is_a_number_or_unknown(core_system, core_as, line, want):
    core_system.program("systemctl", out=BASE + line, has=[NAME])
    got = core_as("agent").call("unit.state", name=NAME)
    assert (got.active, got.job, got.restarts) == ("activating", True, want), got


def test_the_counter_is_asked_in_the_same_call_as_the_state(core_system, core_as):
    core_system.program("systemctl", out=BASE + "NRestarts=2\n", has=[NAME])
    core_as("agent").call("unit.state", name=NAME)
    shows = [c.args for c in core_system.calls("systemctl") if NAME in c.args]
    assert len(shows) == 1, shows
    assert "--property=NRestarts" in shows[0] and "--property=ActiveState" in shows[0], shows


def test_a_silent_systemd_has_no_counter(core_system, core_as):
    core_system.program("systemctl", code=1, err="Failed to connect to bus: No such file or directory\n")
    got = core_as("agent").call("unit.state", name=NAME)
    assert (got.active, got.restarts) == ("", None), got
