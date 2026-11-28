"""store.py — хранилище модуля firewall: отметка «вход открыт всем» в ключах состояния модуля (`st_firewall`).

Отметка `ssh_open_unresolved_seen` — состав имён (через запятую, по алфавиту), о котором уже сказано, что вход
снаружи открыт всем (логическое имя «уже сказано» — `firewall.open_told`).
"""
from __future__ import annotations

from typing import ContextManager, Final

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import owners

OWNER: Final = "agent.firewall"
MODULE: Final = "firewall"
OPEN_SEEN: Final = "ssh_open_unresolved_seen"

def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    def tx(self, *, immediate: bool = False) -> ContextManager[object]:
        return self._kernel.tx(immediate=immediate, owner=MODULE)

    def snapshot(self) -> ContextManager[None]:
        return self._kernel.snapshot()

    def open_seen(self) -> str:
        return self._state.get(OPEN_SEEN) or ""

    def open_seen_put(self, names: str) -> None:
        self._state.put(OPEN_SEEN, names, skip_same=True)

    def open_clear(self) -> None:
        if self.open_seen():
            self._state.put(OPEN_SEEN, "", skip_same=True)


__all__ = ["MODULE", "OPEN_SEEN", "OWNER", "Store", "table_of"]
