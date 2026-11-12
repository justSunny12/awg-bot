"""_ports.py — что докладу шлюза серверу нужно от соседей, которые ещё в прежнем слое.

Каждая операция — ровно то, что зовёт тело; прежний агент отвечал на них своими
методами, и порт зовёт их по имени в момент вызова (тесты и экраны подменяют
их на экземпляре). Части, которых у собранного объекта нет, — как прежде:
`keep_base_note` нет — ничего не делается.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, Sequence

from awgbot.agent.gw._kit import DbOf


class Svc(Protocol):
    def keep_base_note(self) -> None:
        """Мерило чистоты установки — у копии настроек; нет её у объекта — ничего."""

    def cached_status(self, max_age_seconds: float) -> Any: ...

    def link_ok(self, st: Any) -> bool: ...

    def link_role(self) -> str: ...

    def link_standby_known(self) -> bool | None: ...


class Host(Protocol):
    def server_old(self) -> str:
        """Слово «сервер старше 3.3.0» прежнего выбора ступени."""

    def space_ranges(self) -> Sequence[Any]:
        """Диапазоны, где может лежать пространство адресов локальных сетей."""


@dataclass(frozen=True)
class Ports:
    db: DbOf
    svc: Svc
    host: Host
