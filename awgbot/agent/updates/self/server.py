"""server.py — шаг сервера AWG над собой в ходе набора: исполнитель.

Тела — в `_step` (там же правила шага); здесь — исполнитель с прежними именами
без приставки области для прежнего слоя: ответы — итог такта набора `Out`, тот
же объект, что ходит через ход и откат. Операций договора у шага нет: что
сделать серверу, называет такт набора (`FleetOut.server`), исполняет прежний
слой этим исполнителем. Ход набора и его откат — соседи портом.

Память процесса (отметка процесса, от которой шаг, начатый этим процессом,
отличается от шага прежнего) — одна на процесс, на прежнем пути; читается
портом в момент вызова.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.updates.fleet._common import Out, Rec
from awgbot.agent.updates.self import _step
from awgbot.agent.updates.self._serverports import ServerPorts
from awgbot.agent.updates.self._step import SPAWN_GRACE_S, STEP_MAX_S

__all__ = ["SPAWN_GRACE_S", "STEP_MAX_S", "ServerPorts", "ServerStep"]


class ServerStep:
    def __init__(self, *, clock: Clock, ports: ServerPorts) -> None:
        self.clock: Final = clock
        self.p: Final = ports

    def settled(self) -> bool:
        return _step.settled(self)

    def mark(self, run: Rec, kind: str, want: str) -> None:
        _step.mark(self, run, kind, want)

    def wait(self, run: Rec, out: Out) -> bool:
        return _step.wait(self, run, out)

    def act(self, out: Out) -> Out:
        return _step.act(self, out)

    def reserve_held(self) -> str:
        return _step.reserve_held(self)

    def failed(self, reason: str) -> Out:
        return _step.failed(self, reason)

    def revert_failed(self, reason: str) -> Out:
        return _step.revert_failed(self, reason)
