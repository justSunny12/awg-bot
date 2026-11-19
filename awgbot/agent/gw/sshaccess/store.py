"""store.py — хранилище модуля gw.sshaccess: о каком порте sshd уже сказано.

Одна отметка ключом состояния `st_gw_sshaccess` (`port_seen`): порт sshd, за которым таблица обвязки уже
последовала и о котором сказано (логическое имя «уже сказано» — `gw.sshaccess.port_told`). Пусто и отсутствие
ключа значат одно — не говорили; то же значение не пишется вовсе.
"""
from __future__ import annotations

from typing import ContextManager, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import owners

OWNER: Final = "agent.gw.sshaccess"
MODULE: Final = "gw.sshaccess"
PORT_SEEN: Final = "port_seen"


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


class Store:
    def __init__(self, kernel: Kernel, *, clock: Clock, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict, clock=clock)

    def tx(self) -> ContextManager[object]:
        return self._kernel.tx(owner=MODULE)

    def port_seen(self) -> str:
        """Порт sshd, о котором уже сказано; пусто — не говорили."""
        with self._kernel.snapshot():
            return self._state.get(PORT_SEEN) or ""

    def port_seen_put(self, port: int) -> None:
        self._state.put(PORT_SEEN, str(int(port)), skip_same=True)


__all__ = ["MODULE", "OWNER", "PORT_SEEN", "Store", "table_of"]
