"""server.py — шаг сервера AWG над собой в ходе набора: исполнитель.

Тела — в `_step` (там же правила шага); здесь — исполнитель с прежними именами
без приставки области для прежнего слоя: ответы — итог такта набора `Out`, тот
же объект, что ходит через ход и откат. Операций договора у шага нет: что
сделать серверу, называет такт набора (`FleetOut.server`), исполняет прежний
слой этим исполнителем.

Шаг собирается в агенте рядом с набором: ход набора и его откат шаг берёт у
модуля набора той же сборки (`FleetOfStep`), а набор зовёт шаг (ждать, отметить,
сервер не посреди шага) у собранного шага (`fleet_ports`) — они нужны друг другу,
а собираются по очереди, поэтому набор обращается к уже собранному шагу в момент
вызова. Остальное шагу отдаёт прежний слой портами (`StepPorts`).

Память процесса (отметка процесса, от которой шаг, начатый этим процессом,
отличается от шага прежнего) — одна на процесс, на прежнем пути; читается
портом в момент вызова.
"""
from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any, Callable, ContextManager, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.updates.fleet._common import Out, Rec
from awgbot.agent.updates.fleet._ports import Hooks as FleetHooks
from awgbot.agent.updates.fleet._ports import Ports as FleetPorts
from awgbot.agent.updates.self import _step
from awgbot.agent.updates.self._serverports import ServerPorts, StepPorts
from awgbot.agent.updates.self._step import SPAWN_GRACE_S, STEP_MAX_S
from awgbot.agent.updates.model import Reason

if TYPE_CHECKING:
    from awgbot.agent.updates.fleet.ops import Fleet

__all__ = ["SPAWN_GRACE_S", "STEP_MAX_S", "FleetOfStep", "ServerPorts", "ServerStep", "StepPorts", "fleet_ports"]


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

    def reserve_held(self) -> Reason | None:
        return _step.reserve_held(self)

    def failed(self, reason: Reason, data: Rec | None = None) -> Out:
        return _step.failed(self, reason, data)

    def revert_failed(self, reason: Reason) -> Out:
        return _step.revert_failed(self, reason)


class FleetOfStep:
    """Ход набора для шага — модулем набора той же сборки: тот же объект хода, тот же
    замок такта (память процесса набора). Чтение хода — тем же шагом, каким его читает
    сам набор (крючок прежнего слоя): у гостевого экземпляра он отказывает, как прежде
    отказывал шагу сервера, и подмена хода на экземпляре прежнего слоя доходит и сюда."""

    def __init__(self, fleet: Fleet) -> None:
        self._fleet: Final = fleet

    def run(self) -> Rec:
        return self._fleet.p.hooks.run()

    def run_set(self, run: Rec) -> None:
        self._fleet.run_set(run)

    def lock(self) -> ContextManager[Any]:
        return self._fleet.p.memory.lock()

    def rollback_begin(self, run: Rec, out: Out, failed_on: int | str, reason: Reason,
                       data: Rec | None = None) -> Out:
        return self._fleet.rollback_begin(run, out, failed_on, reason, data)

    def backward(self, run: Rec, out: Out) -> Out:
        return self._fleet.backward(run, out)


class _StepOfFleet:
    """Шаги набора: ход, выпуски и начало хода — прежние (их подменяют на экземпляре
    прежнего слоя), шаг сервера — собранным шагом в момент вызова."""

    def __init__(self, hooks: FleetHooks, step: Callable[[], ServerStep]) -> None:
        self._hooks: Final = hooks
        self._step: Final = step

    def run(self) -> Rec:
        return self._hooks.run()

    def releases(self) -> list[Any] | None:
        return self._hooks.releases()

    def server_wait(self, run: Rec, out: Out) -> bool:
        return self._step().wait(run, out)

    def server_mark(self, run: Rec, kind: str, want: str) -> None:
        self._step().mark(run, kind, want)

    def server_settled(self) -> bool:
        return self._step().settled()

    def start(self, tag: Any) -> str:
        return self._hooks.start(tag)


def fleet_ports(ports: FleetPorts, step: Callable[[], ServerStep]) -> FleetPorts:
    """Порты набора, у которых шаг сервера — собранный шаг (`step` — в момент вызова)."""
    return dataclasses.replace(ports, hooks=_StepOfFleet(ports.hooks, step))
