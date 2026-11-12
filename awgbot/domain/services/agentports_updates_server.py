"""
agentports_updates_server.py — порты шага сервера над собой (`agent/updates/self/server.py`)
над прежним слоем.

Каждая операция зовёт прежний метод `services` или функцию прежнего пути по имени
в момент вызова: тесты подменяют `apply_update` и методы резерва на экземпляре,
`marks.revert_check` и `marks.install_busy` — на модуле меток, отметку процесса
`PROC` — на прежнем модуле шага (`domain/fleet/server.py`), и подмена доходит до
тела. Фиксация и откат у службы хоста — пакетом обновлений прежнего пути: отказ —
его словами. Где прежний код спрашивал `hasattr(self, …)` о соседе, порт отвечает
«нет», если соседа нет.

Ход набора и его откат, замок такта шагу отдаёт сборка агента — модулем набора той
же сборки. Шаг у экземпляра один — собранный в агенте (`services.agent.updates_server`):
прежние методы зовут его.
"""
from __future__ import annotations

from awgbot.agent.updates.self.server import StepPorts
from awgbot.common import config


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


def ports(services) -> StepPorts:
    from awgbot.domain.fleet.words import Words
    return StepPorts(marks=_Marks(), host=_Host(), hooks=_Hooks(services), reserve=_Reserve(services), words=Words(),
                     memory=_Memory())
