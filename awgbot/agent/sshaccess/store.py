"""store.py — хранилище модуля sshaccess: о каком порте sshd уже сказано.

Ключ `port_change` — запись идущей смены порта (намерение: пишется до запуска задания, снимается одной
транзакцией с событием исхода). Отметка ключом состояния `st_sshaccess` (`ssh_port_drift_seen`): порт sshd, о расхождении которого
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
CHANGE: Final = "port_change"


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    def tx(self, *, immediate: bool = False) -> ContextManager[object]:
        return self._kernel.tx(owner=MODULE, immediate=immediate)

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

    def change(self) -> str:
        """Запись идущей смены порта (JSON `{from, to, job, at}`); пусто — смены нет."""
        return self._state.get(CHANGE) or ""

    def change_put(self, value: str) -> None:
        """Записать или снять (`""`) смену; пустой ключ не заводится."""
        if value or self.change():
            self._state.put(CHANGE, value, skip_same=True)


__all__ = ["CHANGE", "DRIFT_SEEN", "MODULE", "OWNER", "Store", "table_of"]
