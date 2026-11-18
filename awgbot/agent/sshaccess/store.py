"""store.py — хранилище модуля sshaccess: о каком порте sshd уже сказано.

Одна отметка ключом состояния `st_sshaccess` (`ssh_port_drift_seen`): порт sshd, о расхождении которого
с таблицей такт уже сказал (логическое имя «уже сказано» — `sshaccess.drift_told`). Пустая строка и
отсутствие ключа значат одно — сказать нечего. Отметка — счётчик, а не данные установки: то же
значение не пишется вовсе, пустой ключ такт не заводит.
"""
from __future__ import annotations

from typing import ContextManager, Final

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import owners

OWNER: Final = "agent.sshaccess"
MODULE: Final = "sshaccess"
DRIFT_SEEN: Final = "ssh_port_drift_seen"


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    def tx(self) -> ContextManager[object]:
        return self._kernel.tx(owner=MODULE)

    def snapshot(self) -> ContextManager[None]:
        return self._kernel.snapshot()

    def drift_seen(self) -> str:
        """Порт sshd, о котором уже сказано; пусто — не говорили."""
        return self._state.get(DRIFT_SEEN) or ""

    def drift_seen_put(self, port: int) -> None:
        self._state.put(DRIFT_SEEN, str(int(port)), skip_same=True)

    def drift_clear(self) -> None:
        """Снимается только поставленная отметка: пустой ключ не заводится."""
        if self.drift_seen():
            self._state.put(DRIFT_SEEN, "", skip_same=True)


__all__ = ["DRIFT_SEEN", "MODULE", "OWNER", "Store", "table_of"]
