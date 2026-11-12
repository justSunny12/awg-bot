"""
agentports_updates_server.py — порты шага сервера над собой (`agent/updates/self/server.py`)
над прежним слоем.

Каждая операция зовёт прежний метод `services` или функцию прежнего пути по имени
в момент вызова: тесты подменяют `apply_update` и методы резерва на экземпляре,
`marks.revert_check` и `marks.install_busy` — на модуле меток, отметку процесса
`PROC` — на прежнем модуле шага (`domain/fleet/server.py`), и подмена доходит до
тела. Ход набора и его откат — прежними методами (их тела — в модуле набора),
замок такта — тот же объект памяти процесса набора. Фиксация и откат у службы
хоста — пакетом обновлений прежнего пути: отказ — его словами. Где прежний код
спрашивал `hasattr(self, …)` о соседе, порт отвечает «нет», если соседа нет.

Шаг у экземпляра один (`module`): прежние методы зовут его.
"""
from __future__ import annotations

from awgbot.agent.updates.self.server import ServerPorts, ServerStep
from awgbot.common import config
from awgbot.domain.services.agentports_updates_self import clock


class _Marks:
    def guard_armed(self) -> bool:
        from awgbot.domain.selfupdate import marks
        return marks.guard_armed()

    def install_busy(self) -> bool:
        from awgbot.domain.selfupdate import marks
        return marks.install_busy()

    def revert_check(self) -> int:
        from awgbot.domain.selfupdate import marks
        return marks.revert_check()


class _Host:
    def installed(self) -> str:
        return config.INSTALLED_VERSION

    def commit(self) -> None:
        from awgbot.infra import updates
        updates.commit()

    def revert(self) -> None:
        from awgbot.infra import updates
        updates.revert()


class _FleetRun:
    def __init__(self, services) -> None:
        self._s = services

    def run(self):
        return self._s.fleet_run()

    def run_set(self, run) -> None:
        self._s.fleet_run_set(run)

    def lock(self):
        from awgbot.domain.fleet import order
        return order._LOCK

    def rollback_begin(self, run, out, failed_on, reason):
        return self._s._fleet_rollback_begin(run, out, failed_on, reason)

    def backward(self, run, out):
        return self._s._fleet_backward(run, out)


class _Hooks:
    def __init__(self, services) -> None:
        self._s = services

    def apply_update(self, step, hold: str) -> None:
        self._s.apply_update(step, hold=hold)


class _Reserve:
    def __init__(self, services) -> None:
        self._s = services

    def present(self) -> bool:
        return hasattr(self._s, "reserve_hosting")

    def away(self) -> bool:
        return self._s.reserve_away()

    def hosting(self) -> bool:
        return self._s.reserve_hosting()

    def peer(self) -> str:
        return self._s.reserve_peer_name()

    def pause_cancel(self) -> None:
        if hasattr(self._s, "reserve_quorum_pause_cancel_sync"):
            self._s.reserve_quorum_pause_cancel_sync()


class _Memory:
    def proc(self) -> str:
        from awgbot.domain.fleet import server
        return server.PROC


def ports(services) -> ServerPorts:
    from awgbot.domain.fleet.words import Words
    return ServerPorts(marks=_Marks(), host=_Host(), fleet=_FleetRun(services), hooks=_Hooks(services),
                       reserve=_Reserve(services), words=Words(), memory=_Memory())


def module(services) -> ServerStep:
    """Шаг сервера экземпляра `services` — собирается при первом обращении."""
    got = services.__dict__.get("_update_server")
    if got is None:
        got = services.__dict__.setdefault("_update_server", ServerStep(clock=clock(), ports=ports(services)))
    return got
