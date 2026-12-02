"""Установка, откат и восстановление отвечают, только когда установщик в юните взял замок
установки: до того `update.state` — «занято», а вход заданий закрыт; замка нет весь срок
ожидания — ответ как принято, и хост снова свободен.

Цена ошибки: между ответом `systemd-run` и отметкой установщика «занято» не видно — агент
начинает подключение шлюза, смену ключей линка или ход набора, а служба хоста — задание, и
установщик, взяв замок секундой позже, останавливает её посреди шага: хост наполовину
переделан. Отметка, которая на миг не прочиталась, принятую операцию отказом не делает.
"""
from __future__ import annotations

import json
import os
import threading
from typing import Any, Callable

import pytest

from tests5.core.route.test_core5_route_provision import PARAMS
from tests5.core.update import _make as mk
from tests5.core.update.test_core5_update_jobs import _apply, _provision, routed  # noqa: F401
from tests5.kit.core import outcome, rules
from tests5.kit.core.system import WAIT_S


def _done(system, prog: str) -> None:
    """Подставная программа доведена до ответа (её строка в журнале концов)."""
    path = system.state / rules.DONE
    deadline = threading.Event()
    for _ in range(int(WAIT_S / 0.01)):
        if path.exists() and any(json.loads(line).get("prog") == prog for line in path.read_text().splitlines()):
            return
        deadline.wait(0.01)
    raise AssertionError(f"{prog} не ответил")


def _ops(system) -> dict[str, Callable[[Any], Any]]:
    copy = mk.backup(system)
    return {
        "apply": lambda caller: _apply(caller, refused=False),
        "revert": lambda caller: caller.call("update.revert"),
        "restore": lambda caller: caller.call("update.restore", copy=copy),
    }


OPS = ("apply", "revert", "restore")


@pytest.mark.parametrize("op", OPS)
def test_the_answer_waits_for_the_installer_lock_and_busy_never_drops(routed, core_as, op):  # noqa: F811
    routed.program(mk.SPAWN)                       # юнит поставлен, установщик замок ещё не взял
    run = _ops(routed)[op]
    got: list[Any] = []
    t = threading.Thread(target=lambda: got.append(run(core_as("agent"))), daemon=True)
    t.start()
    try:
        _done(routed, mk.SPAWN)
        state = core_as("agent").call("update.state")
        assert state.busy is True, "между постановкой юнита и замком установщика «свободно»"
        outcome.assert_refusal(_provision(core_as), "busy", "update")
        assert t.is_alive(), f"{op} ответил до замка установщика"
        mk.live_installer(routed)
    finally:
        t.join(30)
    assert got, f"{op} не ответил, когда замок взят"
    assert core_as("agent").call("update.state").busy is True
    outcome.assert_refusal(_provision(core_as), "busy", "update")
    assert routed.calls("systemctl") == [], "задание началось посреди установки"


@pytest.mark.parametrize("op", OPS)
def test_no_lock_for_the_whole_wait_is_accepted_and_frees_the_host(routed, core_fast, core_as, op):  # noqa: F811
    routed.program(mk.SPAWN)                       # установщик отказал и вышел, замка не брал
    got = _ops(routed)[op](core_as("agent"))
    if op == "apply":
        assert got.signed is True
    assert [mk.command(routed, c)[0] for c in mk.spawns(routed)] == [{"apply": "update", "revert": "__update_revert",
                                                                      "restore": "restore"}[op]]
    assert core_as("agent").call("update.state").busy is False
    core_as("agent").call("route.host_put", params=PARAMS)
    core_as("agent").call("route.provision", keepalive="20-40")      # вход заданий открыт


def unreadable_mark(args: list[str], stdin: bytes, state: dict[str, str]) -> tuple[str, str, int]:
    """Юнит поставлен, а на месте отметки — то, что не читается (каталог)."""
    os.makedirs(state["mark"], exist_ok=True)
    return "", "", 0


def test_an_unreadable_mark_while_waiting_is_not_a_refusal(routed, core_fast, core_as):  # noqa: F811
    routed.program(mk.SPAWN, handler="tests5.core.update.test_core5_update_lock_seen:unreadable_mark",
                   state={"mark": str(routed.path(mk.MARK))})
    got = _apply(core_as("agent"), refused=False)
    assert got.signed is True
