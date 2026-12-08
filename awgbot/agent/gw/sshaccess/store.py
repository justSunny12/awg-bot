"""store.py — хранилище модуля gw.sshaccess: о каком порте sshd уже сказано, идущая смена порта.

Ключи состояния `st_gw_sshaccess`:
- `port_seen` — порт sshd, за которым таблица обвязки уже последовала и о котором сказано (логическое имя «уже
  сказано» — `gw.sshaccess.port_told`). Пусто и отсутствие ключа значат одно — не говорили; то же значение не
  пишется вовсе;
- `port_change` — запись идущей смены порта (намерение: пишется до запуска задания, снимается одной транзакцией с
  событием исхода).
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
CHANGE: Final = "port_change"


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


class Store:
    def __init__(self, kernel: Kernel, *, clock: Clock, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict, clock=clock)

    def tx(self, *, immediate: bool = False) -> ContextManager[object]:
        return self._kernel.tx(owner=MODULE, immediate=immediate)

    def port_seen(self) -> str:
        """Порт sshd, о котором уже сказано; пусто — не говорили."""
        with self._kernel.snapshot():
            return self._state.get(PORT_SEEN) or ""

    def port_seen_put(self, port: int) -> None:
        self._state.put(PORT_SEEN, str(int(port)), skip_same=True)

    def change(self) -> str:
        """Запись идущей смены порта (JSON `{from, to, job, at}`); пусто — смены нет."""
        return self._state.get(CHANGE) or ""

    def change_put(self, value: str) -> None:
        """Записать или снять (`""`) смену; пустой ключ не заводится."""
        if value or self.change():
            self._state.put(CHANGE, value, skip_same=True)


__all__ = ["CHANGE", "MODULE", "OWNER", "PORT_SEEN", "Store", "table_of"]
