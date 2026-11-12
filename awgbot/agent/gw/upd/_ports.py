"""_ports.py — что команде обновления на шлюзе нужно от соседей в прежнем слое.

Выпуски GitHub, метки сторожа обновления, поколение AmneziaWG, установка
ступени, слова итогов — у прежнего слоя; прежний агент отвечал на это своими
методами и фасадами, порт зовёт их в момент вызова (тесты подменяют функции
фасадов и методы на экземпляре). Объекты выпусков и ступеней — прежние: тело
читает у них только названные здесь поля.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, Sequence

from awgbot.agent.gw._kit import DbOf, Rec


class Release(Protocol):
    @property
    def version(self) -> Any: ...

    @property
    def tag(self) -> str: ...

    @property
    def sha256(self) -> str: ...

    def usable(self) -> bool: ...

    def awg_generation(self) -> int | None: ...


class Svc(Protocol):
    def rekey_state(self) -> Rec:
        """Состояние смены ключей линка; у объекта нет этой части — пусто."""

    def server_version(self) -> str: ...

    def update_gate(self, server_version: str) -> Any:
        """Условие выбора ступени по версии сервера (прежний `_update_gate` над одним пиром)."""

    def apply_update(self, step: Any, *, hold: str) -> None: ...


class Host(Protocol):
    update_error: type[Exception]                    # отказ GitHub прежнего фасада — как есть

    def installed(self) -> str:
        """Установленная версия."""

    def parse_version(self, ver: str) -> Any: ...

    def list_releases(self) -> Sequence[Release]: ...

    def is_release_build(self, inst: Any, releases: Sequence[Release]) -> bool: ...

    def pick_target(self, inst: Any, releases: Sequence[Release], peer: Any = None) -> Any:
        """Ступень роли шлюза; `peer` не назван — без условия по серверу."""

    def awg_generation(self) -> int | None: ...

    def commit(self) -> None: ...

    def revert(self) -> None: ...

    def guard_armed(self) -> bool: ...

    def install_busy(self) -> bool: ...

    def pop_rolled_mark(self) -> Any: ...

    def revert_check(self) -> int: ...

    def proc(self) -> str:
        """Метка этого процесса агента: его апдейтер ещё не мог перезапустить."""

    def agent_silent(self) -> str:
        """Причина «обновлённый агент не вышел на связь»."""

    def default_note(self) -> Any:
        """Обычный итог своего обновления после перезапуска."""

    def updated_note(self, pending: str) -> Any:
        """Одна строка без звука «агент обновлён до …» по команде сервера."""


@dataclass(frozen=True)
class Ports:
    db: DbOf
    svc: Svc
    host: Host
