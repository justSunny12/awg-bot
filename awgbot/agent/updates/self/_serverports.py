"""_serverports.py — что шагу сервера над собой нужно от соседей в прежнем слое.

Метки установки (`Marks`: сторож взведён, установщик занят, есть ли на что
откатиться — функции меток прежнего пути в момент вызова, их подменяют тесты),
установка и служба хоста (`Host`: версия, фиксация и откат набора — словами
отказа пакета обновлений прежнего пути), ход набора (`FleetRun`: чтение и запись
хода, замок такта, откат набора — модулем набора той же сборки агента), ступень своей установки
(`Hooks`: `apply_update` экземпляра, его подменяют тесты), резерв (`Reserve`),
слова причин, которыми ход хранит их (`Words`), и память процесса (`Memory`:
отметка процесса — одна на процесс, на прежнем пути, его подменяют тесты).

Каждая операция — ровно то, что зовёт тело; читается в момент вызова.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ContextManager, Protocol

from awgbot.agent.updates.fleet._common import Out, Rec
from awgbot.agent.updates.model import Reason


class Marks(Protocol):
    def guard_armed(self) -> bool: ...

    def install_busy(self) -> bool: ...

    def revert_check(self) -> int:
        """0 — есть на что откатиться; иначе нет или не узнать."""


class Host(Protocol):
    def installed(self) -> str: ...

    def commit(self) -> None:
        """`awg-bot __update_commit` у службы хоста; отказ — `UpdateError` словами."""

    def revert(self) -> None:
        """`awg-bot __update_revert` у службы хоста; отказ — `UpdateError` словами."""


class FleetRun(Protocol):
    """Ход набора и его откат — модуль набора той же сборки; тот же объект хода."""

    def run(self) -> Rec:
        """Ход набора, как его хранит модуль набора."""

    def run_set(self, run: Rec) -> None: ...

    def lock(self) -> ContextManager[Any]:
        """Замок такта набора — один на процесс."""

    def rollback_begin(self, run: Rec, out: Out, failed_on: int | str, reason: str) -> Out:
        """Откат набора с причиной словами; ответ — тот же `out`, дополненный."""

    def backward(self, run: Rec, out: Out) -> Out: ...


class Hooks(Protocol):
    def apply_update(self, step: Any, hold: str) -> None:
        """Ступень своей установки с удержанием прежнего (`hold` — id хода);
        отказ — исключение со словами причины."""


class Reserve(Protocol):
    """Пара серверов; роли без пары — «нет»."""

    def present(self) -> bool:
        """Резерв у роли есть."""

    def away(self) -> bool: ...

    def hosting(self) -> bool: ...

    def peer(self) -> str: ...

    def pause_cancel(self) -> None:
        """Снять плановую паузу кворума, попрошенную под ступень; нет кворума — ничего."""


class Words(Protocol):
    def reason(self, reason: Reason) -> str:
        """Слова причины — те, которыми ход хранит её."""


class Memory(Protocol):
    def proc(self) -> str:
        """Отметка этого процесса: шаг, начатый им, ещё не мог дойти до конца."""


@dataclass(frozen=True)
class StepPorts:
    """Что шагу отдаёт прежний слой — всё, кроме хода набора: ход и его откат шагу
    отдаёт сборка агента модулем набора (`ServerPorts.fleet`)."""
    marks: Marks
    host: Host
    hooks: Hooks
    reserve: Reserve
    words: Words
    memory: Memory


@dataclass(frozen=True)
class ServerPorts:
    marks: Marks
    host: Host
    fleet: FleetRun
    hooks: Hooks
    reserve: Reserve
    words: Words
    memory: Memory

    @classmethod
    def of(cls, legacy: StepPorts, fleet: FleetRun) -> ServerPorts:
        return cls(marks=legacy.marks, host=legacy.host, fleet=fleet, hooks=legacy.hooks, reserve=legacy.reserve,
                   words=legacy.words, memory=legacy.memory)
