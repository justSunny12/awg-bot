"""_gate.py — доступ адреса в ядре вслед за записанными причинами.

Обращение к службе хоста — после коммита транзакции, в которой легли причины (`Kernel.after_commit`):
откат не трогает ядро, а замок записи не ждёт её ответа. Что закрыть и что открыть, решается после
коммита по записанному: запись с причиной — адрес закрыт; без причин или записи уже нет — открыт
(осиротевшая блокировка закрыла бы будущего владельца адреса); пока шла транзакция, на запись могла
лечь новая причина — тогда адрес закрыт по праву. Поэтому отметки отката, оставшиеся в памяти потока,
безвредны: следующий коммит сведёт их адреса к записанному.

Записанное читается под замком процесса, а не до него: иначе поток, прочитавший «причин нет», мог бы
отдать список после потока, который успел поставить причину и закрыть адрес, — и открыть адрес при
записанной причине до ближайшей сверки.

Список правится одним шагом «прочитал — поправил — отдал следующим поколением» под замком процесса;
список сдвинул кто-то ещё — шаг повторяется. Служба хоста отказала — строка журнала: расхождение
вернёт такт `blocks.sync`.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final

from awgbot.agent.blocks._host import Host, Image, Stale
from awgbot.agent.blocks.store import Store
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.host import HostRefused

log = logging.getLogger("awgbot.agent")

STALE_TRIES: Final = 3                                   # столько раз шаг повторяется, если список сдвинули

Edit = Callable[[Image], frozenset[str]]


class Gate:
    def __init__(self, kernel: Kernel, store: Store, host: Host) -> None:
        self._kernel: Final = kernel
        self._store: Final = store
        self._host: Final = host
        self._lock: Final = threading.Lock()
        self._local: Final = threading.local()

    def touch(self, device: int, address: str) -> None:
        """Причины записи `device` (адрес `address`) менялись в этой транзакции: свести адрес с ними
        после её коммита."""
        pending: dict[int, str] | None = getattr(self._local, "pending", None)
        if pending is None:
            pending = {}
            self._local.pending = pending
        pending[int(device)] = str(address)
        self._kernel.after_commit(self._flush)

    def _flush(self) -> None:
        pending: dict[int, str] = getattr(self._local, "pending", None) or {}
        self._local.pending = {}
        if not pending:
            return

        def change(image: Image) -> frozenset[str]:
            close: set[str] = set()
            opened: set[str] = set()
            for device, address in pending.items():
                (close if self._store.device(device) else opened).add(address)
            # адрес, который закрывает запись с причиной, не открывает ушедшая запись с тем же адресом
            return frozenset((image.addrs - opened) | close)
        self.edit(change)

    def edit(self, change: Edit) -> bool | None:
        """Принятый список — через `change` (зовётся под замком процесса); тот же — хост не трогается.
        Ответ — изменился ли хост; `None` — не вышло (отказ службы хоста или список меняется быстрее,
        чем удаётся его поправить)."""
        with self._lock:
            try:
                for _ in range(STALE_TRIES):
                    image = self._host.image()
                    want = change(image)
                    if want == image.addrs:
                        return False
                    try:
                        return self._host.put(want, image.gen + 1)
                    except Stale:
                        continue
            except HostRefused as e:
                log.warning("blocks: список блокировок ядра не поправлен: %s", e)
                return None
        log.warning("blocks: список блокировок меняется быстрее, чем удаётся его поправить")
        return None


__all__ = ["Gate", "STALE_TRIES"]
